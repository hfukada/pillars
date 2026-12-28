#!/usr/bin/env python3
"""Pillars review: deterministic harness around focused review agents.

    review.py [TARGET] [--only a,b] [--model M] [--max-budget-usd N] [--out DIR]

TARGET
    (empty)         working tree vs the merge-base with main
    123 | PR URL    a GitHub pull request (needs gh)
    base..head      a git range; a bare branch name means main..branch
    --ci DIR        DIR already holds pr.json and diff.patch (GitHub Action)

What is a model call and what is not:
    scope the change        code
    one agent per pillar    model, all started at once, isolated processes
    one final check agent   model, tries to refute every blocking finding
    verdict rules           code
    report                  code

Writes report.md, result.json and verdict into the output directory and prints
the report. A failed or partial run is NEEDS REVIEW, never APPROVE.
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = "Read,Grep,Glob"
AGENT_TIMEOUT_S = 1200
SCOPE_TIMEOUT_S = 120  # each git or gh call while scoping
EFFORT = os.environ.get("PILLARS_EFFORT", "")  # low | medium | high | xhigh | max
USAGE = []  # one entry per agent call, in completion order

PILLAR_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "summary", "checks", "findings", "questions"],
    "properties": {
        "verdict": {"enum": ["approve", "deny", "needs_review"]},
        "summary": {"type": "string"},
        "checks": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "result", "note"],
            "properties": {
                "id": {"type": "string"},
                "result": {"enum": ["pass", "fail", "unclear", "n/a"]},
                "note": {"type": "string"}}}},
        "findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["check", "severity", "file", "line", "claim",
                         "evidence", "failure_scenario", "fix"],
            "properties": {
                "check": {"type": "string"},
                "severity": {"enum": ["blocking", "advisory"]},
                "file": {"type": "string"},
                "line": {"type": "integer"},
                "claim": {"type": "string"},
                "evidence": {"type": "string"},
                "failure_scenario": {"type": "string"},
                "fix": {"type": "string"}}}},
        "questions": {"type": "array", "items": {"type": "string"}},
    },
}

VERIFY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["results"],
    "properties": {"results": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", "status", "reason"],
        "properties": {
            "id": {"type": "string"},
            "status": {"enum": ["confirmed", "pre_existing", "refuted", "unverifiable"]},
            "reason": {"type": "string"},
            "duplicate_of": {"type": "string"}}}}},
}

CHECKOUT_NOTES = {
    "base branch": "Changed code exists only in the diff; surrounding and "
                   "calling code is readable from the checkout.",
    "head": "The checkout already contains the change, so files show the "
            "new code. The diff tells you what changed.",
}


# ---------- scope (code) ----------

def sh(*cmd, ok=(0,)):
    """Run a command and return its stdout. Exit codes outside `ok` end the run."""
    try:
        p = subprocess.run(cmd, encoding="utf-8", errors="replace", capture_output=True,
                           timeout=SCOPE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        sys.exit(f"pillars: {' '.join(cmd)} timed out after {SCOPE_TIMEOUT_S}s")
    except FileNotFoundError:
        sys.exit(f"pillars: {cmd[0]} is not installed")
    if p.returncode not in ok:
        sys.exit(f"pillars: {' '.join(cmd)} failed: {p.stderr.strip()}")
    return p.stdout


def main_branch():
    for ref in ("origin/HEAD", "main", "master"):
        if subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref],
                          capture_output=True).returncode == 0:
            return ref
    sys.exit("pillars: cannot find a main branch; pass base..head")


def scope(target, work):
    """Write diff.patch and pr.json into work. Returns (label, checkout)."""
    diff, manifest = work / "diff.patch", work / "pr.json"
    m = re.fullmatch(r"(?:https://github\.com/[^/\s]+/[^/\s]+/pull/)?(\d+)/?", target)
    if m:
        n = m.group(1)
        ref = target if target.startswith("https://") else n
        meta = sh("gh", "pr", "view", ref, "--json",
                  "number,title,body,baseRefName,headRefName,headRefOid,isCrossRepository,files,commits")
        manifest.write_text(meta, encoding="utf-8")
        diff.write_text(encoding="utf-8", data=sh("gh", "pr", "diff", ref))
        # Outside a git repo, or on any other commit, files show the old code.
        here = sh("git", "rev-parse", "HEAD", ok=(0, 128)).strip()
        return f"PR #{n}", "head" if here and here == json.loads(meta).get("headRefOid") else "base branch"
    if target:
        base, head = target.split("..", 1) if ".." in target else (main_branch(), target)
        base, head = base.rstrip("."), head.lstrip(".") or "HEAD"
        diff.write_text(encoding="utf-8", data=sh("git", "diff", f"{base}...{head}"))
        label = f"{base}..{head}"
        log_range = f"{base}..{head}"
        current = sh("git", "rev-parse", "HEAD").strip()
        checkout = "head" if sh("git", "rev-parse", head).strip() == current else "base branch"
    else:
        base = sh("git", "merge-base", "HEAD", main_branch()).strip()
        # git diff leaves out files git does not track yet; a new file that was
        # never added is still part of the change, so append each as an addition.
        untracked = [f for f in sh("git", "ls-files", "--others", "--exclude-standard", "-z").split("\0") if f]
        diff.write_text(encoding="utf-8", data=sh("git", "diff", base) + "".join(
            sh("git", "diff", "--no-index", "--", os.devnull, f, ok=(0, 1)) for f in untracked))
        label, log_range, checkout = "working tree vs main", f"{base}..HEAD", "head"
    subjects = [s for s in sh("git", "log", "--format=%s", log_range).splitlines() if s]
    bodies = sh("git", "log", "--format=%b", log_range).strip()
    files = [f for f in sh("git", "diff", "--name-only", *(
        [f"{base}...{head}"] if target else [base])).splitlines() if f]
    if not target:
        files += untracked
    manifest.write_text(json.dumps({
        "title": subjects[-1] if subjects else "",
        "body": bodies,
        "commits": [{"messageHeadline": s} for s in subjects],
        "files": [{"path": f} for f in files],
    }, indent=2), encoding="utf-8")
    return label, checkout


# ---------- agents (model) ----------

def run_agent(prompt, schema, dirs, model, budget):
    """One isolated, read-only claude process. Returns (output|None, cost, error)."""
    cmd = ["claude", "-p", "--restricted", "--strict-mcp-config",
           "--tools", TOOLS, "--allowedTools", TOOLS,
           "--output-format", "json", "--json-schema", json.dumps(schema)]
    for d in dirs:
        cmd += ["--add-dir", str(d)]
    if model:
        cmd += ["--model", model]
    if EFFORT:
        cmd += ["--effort", EFFORT]
    if budget:
        cmd += ["--max-budget-usd", f"{budget:.2f}"]
    try:
        p = subprocess.run(cmd, input=prompt, encoding="utf-8", errors="replace",
                           capture_output=True, timeout=AGENT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None, 0.0, f"timed out after {AGENT_TIMEOUT_S}s"
    except FileNotFoundError:
        return None, 0.0, "claude is not installed"
    try:
        res = json.loads(p.stdout)
    except ValueError:
        return None, 0.0, (p.stderr or p.stdout or f"exit {p.returncode}").strip()[-500:]
    cost = float(res.get("total_cost_usd") or 0)
    u = res.get("usage") or {}
    USAGE.append({"cost_usd": round(cost, 4), "turns": res.get("num_turns"),
                  "seconds": round((res.get("duration_ms") or 0) / 1000),
                  "input": u.get("input_tokens"), "cache_write": u.get("cache_creation_input_tokens"),
                  "cache_read": u.get("cache_read_input_tokens"), "output": u.get("output_tokens")})
    out = res.get("structured_output")
    if res.get("is_error") or not isinstance(out, dict):
        return None, cost, str(res.get("result") or res.get("subtype") or "no structured output")[-500:]
    return out, cost, None


def load_pillars(only):
    pillars = []
    for path in sorted((HERE / "pillars").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        pid = (re.search(r"^id:\s*`?([\w-]+)`?", text, re.M) or [None, path.stem])[1]
        name = (re.search(r"^# Pillar:\s*(.+)$", text, re.M) or [None, pid.title()])[1].strip()
        checks = re.findall(r"^- \*\*([A-Z]+\d+) ([^*]+?)\.?\*\*", text, re.M)
        pillars.append({"id": pid, "name": name, "text": text, "checks": checks})
    if only:
        unknown = set(only) - {p["id"] for p in pillars}
        if unknown:
            sys.exit(f"pillars: unknown pillar id(s): {', '.join(sorted(unknown))}")
        pillars = [p for p in pillars if p["id"] in only]
    if not pillars:
        sys.exit("pillars: no pillars to run")
    return pillars


def fill(template, **values):
    for k, v in values.items():
        template = template.replace("{" + k + "}", str(v))
    return template


# ---------- verdict (code) ----------

def decide(pillar, out, err, verified):
    """Apply the fixed rules to one pillar. Mutates and returns a result dict."""
    r = {"id": pillar["id"], "name": pillar["name"], "error": err,
         "checks": [], "blocking": [], "advisory": [], "dismissed": [],
         "questions": [], "summary": ""}
    if out is None:
        r.update(verdict="needs_review", summary="The reviewer did not complete.",
                 questions=[f"The {pillar['name']} reviewer failed ({err}); this pillar was not reviewed."])
        return r
    reported = {c["id"]: c for c in out["checks"]}
    for cid, title in pillar["checks"]:
        c = reported.get(cid)
        r["checks"].append({"id": cid, "title": title,
                            "result": c["result"] if c else "unclear",
                            "note": c["note"] if c else "Not reported by the reviewer."})
    r["questions"] = list(out["questions"])
    for f in out["findings"]:
        if f["severity"] != "blocking":
            r["advisory"].append(f)
            continue
        v = verified.get(f["id"], {"status": "unverifiable", "reason": "The final check returned no result for this finding."})
        f["verification"] = v
        if v["status"] == "confirmed":
            r["blocking"].append(f)
        elif v["status"] == "pre_existing":
            r["advisory"].append(f)  # true, but not this change's doing
        elif v["status"] == "refuted":
            r["dismissed"].append(f)
        else:
            r["questions"].append(f"Could not verify [{esc(f['check'])}] {f['claim']} — {v['reason']}")
    unclear = [c for c in r["checks"] if c["result"] == "unclear"]
    if r["blocking"]:
        r["verdict"] = "deny"
        r["summary"] = r["blocking"][0]["claim"]
    elif r["questions"] or unclear or out["verdict"] != "approve":
        # Includes a reviewer that said deny with nothing confirmed to back it:
        # that is a person's call, never an approve.
        r["verdict"] = "needs_review"
        if r["questions"]:
            r["summary"] = r["questions"][0]
        elif unclear:
            r["summary"] = f"{unclear[0]['id']} unclear: {unclear[0]['note']}"
        else:
            r["summary"] = out["summary"]
    else:
        r["verdict"] = "approve"
        r["summary"] = out["summary"]
    return r


def overall(results):
    calls = {r["verdict"] for r in results}
    return "DENY" if "deny" in calls else "NEEDS REVIEW" if "needs_review" in calls else "APPROVE"


# ---------- report (code) ----------

ICON = {"approve": "✅ approve", "deny": "❌ deny", "needs_review": "⚠️ needs review"}


def esc(s):
    """Reviewer text is derived from untrusted input: keep it from breaking
    the layout, opening HTML, or pinging people."""
    s = " ".join(str(s).split())
    return (s.replace("<", "&lt;").replace("|", "\\|").replace("@", "@\u200b")
             .replace("](", "]\u200b("))  # no live links or images


def short(s, n=160):
    s = esc(s)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def loc(f):
    return f"`{esc(f['file']).replace('`', '')}:{f['line']}`" if f.get("file") else ""


def advisory_line(f):
    was = " (already present before this change)" if f.get("verification") else ""
    return f"- [{esc(f['check'])}] {loc(f)} — {esc(f['claim'])}{was}"


def render(label, intent, results, verdict, note=""):
    L = [f"# Pillars: {verdict}", "", f"{esc(label)} · intent: {short(intent) if intent else 'unstated'}", ""]
    if note:
        L += [note, ""]
    L += ["| Pillar | Call | Why |", "|---|---|---|"]
    L += [f"| {r['name']} | {ICON[r['verdict']]} | {short(r['summary'])} |" for r in results]
    L.append("")

    top = [(r, f) for r in results for f in r["blocking"]
           if not f["verification"].get("duplicate_of")]
    qs = [(r, q) for r in results for q in r["questions"]]
    if top or qs:
        L.append("### Top items")
        items = [f"❌ **{r['name']}** {loc(f)} — {short(f['claim'], 200)}" for r, f in top]
        items += [f"⚠️ **{r['name']}** — {esc(q)}" for r, q in qs]
        L += [f"{i}. {t}" for i, t in enumerate(items[:5], 1)]
        if len(items) > 5:
            L += ["", f"{len(items) - 5} more in the pillar sections below."]
        L.append("")

    for r in results:
        L += ["<details>",
              f"<summary><b>{r['name']} — {r['verdict'].replace('_', ' ')}</b> · "
              f"{len(r['blocking'])} blocking · {len(r['advisory'])} advisory · "
              f"{len(r['questions'])} question{'' if len(r['questions']) == 1 else 's'}</summary>", ""]
        if r["checks"]:
            L += ["| Check | Result | Note |", "|---|---|---|"]
            L += [f"| {c['id']} {c['title']} | {c['result']} | {esc(c['note'])} |" for c in r["checks"]]
            L.append("")
        if r["blocking"]:
            L.append("**Blocking**")
            for f in r["blocking"]:
                dup = f["verification"].get("duplicate_of")
                L += [f"- [{esc(f['check'])}] {loc(f)} — {esc(f['claim'])}" + (f" (same defect as {dup})" if dup else ""),
                      f"  - Evidence: {esc(f['evidence'])}",
                      f"  - Fails when: {esc(f['failure_scenario'])}",
                      f"  - Fix: {esc(f['fix'])}"]
            L.append("")
        if r["questions"]:
            L += ["**Needs a human**"] + [f"- {esc(q)}" for q in r["questions"]] + [""]
        if r["advisory"]:
            L += ["**Advisory**"] + [advisory_line(f) for f in r["advisory"]] + [""]
        if r["dismissed"]:
            L += ["**Dismissed by the final check**"]
            L += [f"- [{esc(f['check'])}] {esc(f['claim'])} — {esc(f['verification']['reason'])}" for f in r["dismissed"]]
            L.append("")
        L += ["</details>", ""]
    return "\n".join(L)


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?", default="")
    ap.add_argument("--ci", metavar="DIR")
    ap.add_argument("--only", default=os.environ.get("PILLARS_ONLY", ""))
    ap.add_argument("--model", default=os.environ.get("PILLARS_MODEL", ""))
    ap.add_argument("--verify-model", default=os.environ.get("PILLARS_VERIFY_MODEL", ""),
                    help="model for the final check (default: same as --model)")
    ap.add_argument("--max-budget-usd", type=float,
                    default=float(os.environ.get("PILLARS_MAX_BUDGET_USD") or 0))
    ap.add_argument("--out", metavar="DIR")
    a = ap.parse_args()

    pillars = load_pillars([s.strip() for s in a.only.split(",") if s.strip()])

    if a.ci:
        work = Path(a.ci).resolve()
        label, checkout = "", "base branch"
        for f in ("pr.json", "diff.patch"):
            if not (work / f).is_file():
                sys.exit(f"pillars: missing {work / f}")
    else:
        work = Path(a.out).resolve() if a.out else Path(tempfile.mkdtemp(prefix="pillars-"))
        work.mkdir(parents=True, exist_ok=True)
        label, checkout = scope(a.target, work)

    diff, manifest = work / "diff.patch", work / "pr.json"
    meta = json.loads(manifest.read_text(encoding="utf-8"))
    if not label:
        label = f"PR #{meta['number']}" if meta.get("number") else "change"
    intent = meta.get("title") or ""
    if not diff.read_text(encoding="utf-8", errors="replace").strip():
        print("pillars: empty diff, nothing to review")
        return

    ctx = dict(diff=diff, manifest=manifest, checkout=checkout,
               checkout_note=CHECKOUT_NOTES[checkout])
    per_agent = a.max_budget_usd / (len(pillars) + 1) if a.max_budget_usd else 0
    pillar_tmpl = (HERE / "prompts" / "pillar.md").read_text(encoding="utf-8")

    # Every pillar starts at once, each in its own process with its own context.
    with cf.ThreadPoolExecutor(len(pillars)) as pool:
        futures = [pool.submit(run_agent, fill(pillar_tmpl, pillar=p["text"], **ctx),
                               PILLAR_SCHEMA, [work], a.model, per_agent) for p in pillars]
        raw = [f.result() for f in futures]

    cost = sum(c for _, c, _ in raw)
    blocking = []
    for p, (out, _, _) in zip(pillars, raw):
        for i, f in enumerate((out or {}).get("findings", []), 1):
            f["id"] = f"{p['id']}-{i}"
            if f["severity"] == "blocking":
                blocking.append({"pillar": p["id"], **f})

    # One final agent checks what the pillars claimed. Nothing to check, no call.
    verified, verify_error = {}, None
    if blocking:
        (work / "findings.json").write_text(json.dumps(blocking, indent=2), encoding="utf-8")
        out, c, verify_error = run_agent(
            fill((HERE / "prompts" / "verify.md").read_text(encoding="utf-8"),
                 findings=work / "findings.json", **ctx),
            VERIFY_SCHEMA, [work], a.verify_model or a.model, per_agent)
        cost += c
        ids = {f["id"] for f in blocking}
        for v in (out or {}).get("results", []):
            if v["id"] in ids:
                if v.get("duplicate_of") not in ids or v.get("duplicate_of") == v["id"]:
                    v.pop("duplicate_of", None)
                verified[v["id"]] = v

    results = [decide(p, out, err, verified) for p, (out, _, err) in zip(pillars, raw)]
    # A duplicate only collapses into a finding that itself stands.
    standing = {f["id"] for r in results for f in r["blocking"]}
    for r in results:
        for f in r["blocking"]:
            if f["verification"].get("duplicate_of") not in standing:
                f["verification"].pop("duplicate_of", None)

    verdict = overall(results)
    note = f"The final check did not complete ({esc(verify_error)}); blocking findings are unverified." if verify_error else ""
    report = render(label, intent, results, verdict, note)

    (work / "report.md").write_text(report, encoding="utf-8")
    (work / "verdict").write_text(verdict + "\n", encoding="utf-8")
    (work / "result.json").write_text(json.dumps({
        "verdict": verdict, "target": label, "cost_usd": round(cost, 4),
        "model": a.model or "default", "agents": USAGE, "pillars": results}, indent=2), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(report)
    print(f"pillars verdict: {verdict} | ${cost:.2f} | {work}", file=sys.stderr)


if __name__ == "__main__":
    main()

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
    one fix agent           model, only if something is left to fix or decide
    checking the fixes      code
    verdict rules           code
    report                  code

Writes report.md, result.json, verdict and review.json (the fixes as GitHub
suggestions) into the output directory and prints the report. A failed or
partial run is NEEDS REVIEW, never APPROVE.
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

FIX_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["fixes", "skipped"],
    "properties": {
        "fixes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["for", "label", "edits"],
            "properties": {
                "for": {"type": "string"},
                "label": {"type": "string"},
                "edits": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["file", "start_line", "end_line", "replacement"],
                    "properties": {
                        "file": {"type": "string"},
                        "start_line": {"type": "integer"},
                        "end_line": {"type": "integer"},
                        "replacement": {"type": "string"}}}}}}},
        "skipped": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["for", "reason"],
            "properties": {"for": {"type": "string"}, "reason": {"type": "string"}}}},
    },
}

# What still counts as a trivial fix. Anything larger is a person's job.
MAX_EDITS_PER_FIX = 6
MAX_LINES_PER_EDIT = 40
FIX_MARKER = "<!-- pillars-fix -->"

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
        # Checks whose findings never get a suggested fix (a `no-fix:` line).
        no_fix = set(re.findall(r"[A-Z]+\d+", (re.search(r"^no-fix:(.*)$", text, re.M) or ["", ""])[1]))
        pillars.append({"id": pid, "name": name, "text": text, "checks": checks, "no_fix": no_fix})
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
         "questions": [], "summary": "", "fixes": {}, "unfixed": {}}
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
    if "deny" in calls:
        # Every reason to deny comes with a fix that passed the checks in code.
        blocking = [f for r in results for f in r["blocking"]]
        fixable = blocking and all(fixes_for(results, f) for f in blocking)
        return "AUTO-FIX" if fixable else "DENY"
    return "NEEDS REVIEW" if "needs_review" in calls else "APPROVE"


# ---------- fixes (code) ----------

def new_side(diff_text):
    """Lines a fix may touch: {file: {line number: (hunk number, text)}} for the
    new side of every hunk. GitHub accepts suggestions on these lines only."""
    files, lines, hunk, n = {}, None, 0, 0
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            lines = None
        elif raw.startswith("+++ "):
            path = raw[4:].split("\t")[0]
            lines = None if path == "/dev/null" else files.setdefault(path[2:] if path[:2] == "b/" else path, {})
        elif raw.startswith("@@ ") and lines is not None:
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", raw)
            hunk, n = hunk + 1, int(m.group(1)) if m else 0
        elif lines is not None and n and raw[:1] in ("+", " "):
            lines[n] = (hunk, raw[1:])
            n += 1
    return files


def check_fix(fix, lines):
    """Why a fix cannot be offered as it stands, or None. Sets `old` on each edit."""
    edits = fix["edits"]
    if not 1 <= len(edits) <= MAX_EDITS_PER_FIX:
        return f"it has {len(edits)} edits; the limit is {MAX_EDITS_PER_FIX}"
    taken = set()
    for e in edits:
        span = range(e["start_line"], e["end_line"] + 1)
        at = f"{e['file']}:{e['start_line']}"
        known = lines.get(e["file"], {})
        if not span or any(n not in known for n in span):
            return f"{at} is outside the lines this change shows"
        if len({known[n][0] for n in span}) > 1:
            return f"{at} spans two separate parts of the diff"
        e["replacement"] = e["replacement"].rstrip("\n")
        new = e["replacement"].split("\n") if e["replacement"] else []
        e["old"] = [known[n][1] for n in span]
        if max(len(span), len(new)) > MAX_LINES_PER_EDIT:
            return f"{at} is over {MAX_LINES_PER_EDIT} lines"
        if new == e["old"]:
            return f"{at} changes nothing"
        here = {(e["file"], n) for n in span}
        if here & taken:
            return f"{at} overlaps another edit of the same fix"
        taken |= here
    return None


def spots(fix):
    return {(e["file"], n) for e in fix["edits"] for n in range(e["start_line"], e["end_line"] + 1)}


def attach_fixes(results, out, lines):
    """Keep the fixes that pass the checks; put them on their pillar's result."""
    items = {}
    for r in results:
        for f in r["blocking"]:
            if not f["verification"].get("duplicate_of"):
                items[f["id"]] = (r, True)
        for i in range(len(r["questions"])):
            items[f"{r['id']}-q{i + 1}"] = (r, False)
    used = set()  # lines already claimed by the fix for a blocking finding
    for fix in (out or {}).get("fixes", []):
        if fix["for"] not in items:
            continue
        r, blocking = items[fix["for"]]
        why = check_fix(fix, lines)
        if not why and blocking and r["fixes"].get(fix["for"]):
            why = "a fix for this finding was already accepted"
        if not why and blocking and spots(fix) & used:
            why = "it touches lines another finding's fix already changes"
        if why:
            r["unfixed"].setdefault(fix["for"], f"The offered fix was not usable: {why}.")
            continue
        if blocking:
            used |= spots(fix)
        r["fixes"].setdefault(fix["for"], []).append(fix)
    for s in (out or {}).get("skipped", []):
        if s["for"] in items:
            items[s["for"]][0]["unfixed"].setdefault(s["for"], s["reason"])
    for r in results:  # a finding with a fix has nothing left to explain
        r["unfixed"] = {k: v for k, v in r["unfixed"].items() if k not in r["fixes"]}


def fixes_for(results, f):
    """Fixes for a blocking finding; a duplicate is fixed by its original's fix."""
    key = f["verification"].get("duplicate_of") or f["id"]
    return next((r["fixes"][key] for r in results if key in r["fixes"]), [])


def indent(text, n):
    return "\n".join(" " * n + l if l else l for l in text.split("\n"))


def fence(text, lang=""):
    """A code block whose fence is longer than any run of backticks inside."""
    ticks = "`" * max(3, 1 + max((len(m) for m in re.findall(r"`+", text)), default=0))
    return f"{ticks}{lang}\n{text}\n{ticks}" if text else f"{ticks}{lang}\n{ticks}"


def as_diff(fix):
    out = []
    for e in fix["edits"]:
        out.append(f"@@ {e['file']}:{e['start_line']} @@")
        out += ["-" + l for l in e["old"]]
        out += ["+" + l for l in e["replacement"].split("\n")] if e["replacement"] else []
    return fence("\n".join(out), "diff")


def suggestions(results, head_sha=""):
    """The fixes as one GitHub pull request review, ready to POST."""
    comments = []
    for r in results:
        asked = {f"{r['id']}-q{i + 1}": q for i, q in enumerate(r["questions"])}
        found = {f["id"]: f for f in r["blocking"]}
        for key, fixes in r["fixes"].items():
            for n, fix in enumerate(fixes, 1):
                if key in found:
                    head = f"**Pillars fix** · [{esc(found[key]['check'])}] {esc(found[key]['claim'])}"
                else:
                    head = (f"**Pillars option {n} of {len(fixes)}: {esc(fix['label'])}** · "
                            f"apply at most one option · {esc(asked[key])}")
                for i, e in enumerate(fix["edits"], 1):
                    part = f" (part {i} of {len(fix['edits'])}; apply all parts together)" if len(fix["edits"]) > 1 else ""
                    c = {"path": e["file"], "line": e["end_line"], "side": "RIGHT",
                         "body": f"{FIX_MARKER}\n{head}{part}\n\n{fence(e['replacement'], 'suggestion')}"}
                    if e["start_line"] != e["end_line"]:
                        c.update(start_line=e["start_line"], start_side="RIGHT")
                    comments.append(c)
    review = {"event": "COMMENT", "comments": comments,
              "body": f"{FIX_MARKER}\nPillars suggested {len(comments)} change{'' if len(comments) == 1 else 's'}. "
                      "They were written by a model and have not been run. Read each one before "
                      "committing it, then run the review again."}
    if head_sha:
        review["commit_id"] = head_sha
    return review


# ---------- report (code) ----------

ICON = {"approve": "✅ approve", "deny": "❌ deny", "needs_review": "⚠️ needs review"}
FIX_NOTE = ("Every reason to deny has a suggested fix below. The fixes were written by a "
            "model and have not been run: read each one, apply it, then review again.")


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
    for r in results:
        fixed = r["blocking"] and all(fixes_for(results, f) for f in r["blocking"])
        L.append(f"| {r['name']} | {ICON[r['verdict']]}{' · 🔧 fix offered' if fixed else ''} | {short(r['summary'])} |")
    L.append("")

    top = [(r, f) for r in results for f in r["blocking"]
           if not f["verification"].get("duplicate_of")]
    qs = [(r, q) for r in results for q in r["questions"]]
    if top or qs:
        L.append("### Top items")
        items = [f"{'🔧' if fixes_for(results, f) else '❌'} **{r['name']}** {loc(f)} — {short(f['claim'], 200)}"
                 for r, f in top]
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
                if not dup:
                    for fix in r["fixes"].get(f["id"], []):
                        L += [f"  - 🔧 Suggested fix: {esc(fix['label'])}", "", indent(as_diff(fix), 4), ""]
                    if f["id"] in r["unfixed"]:
                        L.append(f"  - No suggested fix: {esc(r['unfixed'][f['id']])}")
            L.append("")
        if r["questions"]:
            L.append("**Needs a human**")
            for i, q in enumerate(r["questions"], 1):
                L.append(f"- {esc(q)}")
                options = r["fixes"].get(f"{r['id']}-q{i}", [])
                for n, fix in enumerate(options, 1):
                    L += [f"  - 🔧 Option {n} of {len(options)}: {esc(fix['label'])}", "", indent(as_diff(fix), 4), ""]
            L.append("")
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
    ap.add_argument("--no-fix", action="store_true", default=os.environ.get("PILLARS_FIX") == "0",
                    help="do not write suggested fixes; the call is then never AUTO-FIX")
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
    per_agent = a.max_budget_usd / (len(pillars) + (1 if a.no_fix else 2)) if a.max_budget_usd else 0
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

    # One agent writes small fixes for what stands and options for what a person
    # must decide. Code decides which of them are fit to offer.
    # Some checks never get one: a fix would reprint what should not be repeated
    # (a secret, personal data) or would only hide what a person has to deal with.
    for p, r in zip(pillars, results):
        for f in r["blocking"]:
            if f["check"] in p["no_fix"]:
                r["unfixed"][f["id"]] = f"{f['check']} findings are never fixed automatically."
    todo = {"blocking": [{"pillar": r["id"], **{k: v for k, v in f.items() if k != "verification"}}
                         for r in results for f in r["blocking"]
                         if not f["verification"].get("duplicate_of") and f["id"] not in r["unfixed"]],
            "questions": [{"id": f"{r['id']}-q{i}", "pillar": r["id"], "question": q}
                          for r in results for i, q in enumerate(r["questions"], 1)]}
    fix_error = None
    if not a.no_fix and (todo["blocking"] or todo["questions"]):
        (work / "fix_items.json").write_text(json.dumps(todo, indent=2), encoding="utf-8")
        out, c, fix_error = run_agent(
            fill((HERE / "prompts" / "fix.md").read_text(encoding="utf-8"),
                 items=work / "fix_items.json", max_edits=MAX_EDITS_PER_FIX,
                 max_lines=MAX_LINES_PER_EDIT, **ctx),
            FIX_SCHEMA, [work], a.model, per_agent)
        cost += c
        attach_fixes(results, out, new_side(diff.read_text(encoding="utf-8", errors="replace")))

    verdict = overall(results)
    notes = []
    if verify_error:
        notes.append(f"The final check did not complete ({esc(verify_error)}); blocking findings are unverified.")
    if fix_error:
        notes.append(f"No fixes could be suggested ({esc(fix_error)}).")
    if verdict == "AUTO-FIX":
        notes.append(FIX_NOTE)
    note = "\n\n".join(notes)
    report = render(label, intent, results, verdict, note)

    (work / "report.md").write_text(report, encoding="utf-8")
    (work / "verdict").write_text(verdict + "\n", encoding="utf-8")
    (work / "review.json").write_text(json.dumps(suggestions(results, meta.get("headRefOid") or "")), encoding="utf-8")
    (work / "result.json").write_text(json.dumps({
        "verdict": verdict, "target": label, "cost_usd": round(cost, 4),
        "model": a.model or "default", "agents": USAGE, "pillars": results}, indent=2), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(report)
    print(f"pillars verdict: {verdict} | ${cost:.2f} | {work}", file=sys.stderr)


if __name__ == "__main__":
    main()

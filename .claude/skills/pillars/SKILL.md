---
name: pillars
description: Multi-pillar code review of a pull request or git diff. One focused agent per pillar (Quality, Externality, Functional) plus one final check agent, with a rule-based APPROVE / AUTO-FIX / DENY / NEEDS REVIEW call and small suggested fixes. Use when the user asks for a pillars review, or for an approve/deny call on a PR, branch, or diff.
argument-hint: "[PR number | PR URL | <base>..<head> | branch | (empty = working tree vs main)] [--only quality,functional] [--model M]"
---

# Pillars review

The review is run by `review.py`, in the same directory as this file. You do
not review the code, write agent prompts, or decide the verdict: the script
does all of that the same way every time.

1. Run it from the repository being reviewed, passing the arguments through:

   ```
   python3 <this directory>/review.py $ARGUMENTS
   ```

   It usually takes 3 to 8 minutes. Each of its three stages may take up to 20
   minutes before the script gives up on it, so run it in the background and
   wait for it to finish; do not cut it off sooner.

2. Show the user the report it prints, unchanged. Do not summarize, re-rank,
   or soften it, and do not add your own findings.

3. If the call is AUTO-FIX and the user asks you to apply the fixes, apply
   exactly the diffs in the report, nothing more, then offer to run the review
   again. Do not apply them unasked.

4. If it exits non-zero, show the error. Do not fall back to reviewing the
   change yourself and presenting that as a pillars verdict.

## What the script does

| Step | Done by |
|---|---|
| Scope: resolve the target to a diff and a manifest | code |
| One agent per file in `pillars/`, all started at once, each in its own process | model |
| One final agent tries to refute every blocking finding and marks duplicates | model |
| One fix agent writes a small edit for each confirmed finding, and options for questions; skipped when there is nothing to fix or decide, or with `--no-fix` | model |
| Checking each fix: only lines the diff shows, one hunk, size limits, no overlap | code |
| Verdict rules | code |
| Report | code |

- Agents get the pillar file, the diff, and the manifest. They can read files
  and nothing else: no shell, no network, no edits.
- Agents never see each other's output. Only the final check sees findings,
  and it sees them without the reviewers' verdicts.
- Prompts are `prompts/pillar.md`, `prompts/verify.md` and `prompts/fix.md`. Pillars are the
  files in `pillars/`; adding a file adds a pillar.

## Verdict rules

Per pillar:

| Condition | Call |
|---|---|
| a blocking finding the final check confirmed | `deny` |
| else a question for a human, an `unclear` or unreported check, an unverifiable finding, a reviewer that said `deny` with no confirmed finding, or a reviewer that failed | `needs_review` |
| otherwise | `approve` |

Overall: any `deny` → **DENY**, or **AUTO-FIX** when every confirmed blocking
finding has a suggested fix that passed the checks; else any `needs_review` →
**NEEDS REVIEW**; else **APPROVE**. AUTO-FIX is still a no as the code stands:
the fixes are written by a model and are not run, and nothing applies them
without a person. Advisory findings never affect the call. A blocking finding
the final check finds true but already present before the change is listed as
advisory.

## Output

`report.md`, `result.json` (the same content, structured, with cost),
`verdict` and `review.json` (the fixes as a GitHub review with suggestions)
are written to the directory named on the last line of stderr, or to
`--out DIR`.

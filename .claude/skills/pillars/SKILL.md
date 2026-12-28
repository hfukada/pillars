---
name: pillars
description: Multi-pillar code review of a pull request or git diff. One focused agent per pillar (Quality, Externality, Functional) plus one final check agent, with a rule-based APPROVE / DENY / NEEDS REVIEW call. Use when the user asks for a pillars review, or for an approve/deny call on a PR, branch, or diff.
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

   It usually takes 3 to 6 minutes. Each of its two stages may take up to 20
   minutes before the script gives up on it, so run it in the background and
   wait for it to finish; do not cut it off sooner.

2. Show the user the report it prints, unchanged. Do not summarize, re-rank,
   or soften it, and do not add your own findings.

3. If it exits non-zero, show the error. Do not fall back to reviewing the
   change yourself and presenting that as a pillars verdict.

## What the script does

| Step | Done by |
|---|---|
| Scope: resolve the target to a diff and a manifest | code |
| One agent per file in `pillars/`, all started at once, each in its own process | model |
| One final agent tries to refute every blocking finding and marks duplicates | model |
| Verdict rules | code |
| Report | code |

- Agents get the pillar file, the diff, and the manifest. They can read files
  and nothing else: no shell, no network, no edits.
- Agents never see each other's output. Only the final check sees findings,
  and it sees them without the reviewers' verdicts.
- Prompts are `prompts/pillar.md` and `prompts/verify.md`. Pillars are the
  files in `pillars/`; adding a file adds a pillar.

## Verdict rules

Per pillar:

| Condition | Call |
|---|---|
| a blocking finding the final check confirmed | `deny` |
| else a question for a human, an `unclear` or unreported check, an unverifiable finding, a reviewer that said `deny` with no confirmed finding, or a reviewer that failed | `needs_review` |
| otherwise | `approve` |

Overall: any `deny` → **DENY**; else any `needs_review` → **NEEDS REVIEW**;
else **APPROVE**. Advisory findings never affect the call. A blocking finding
the final check finds true but already present before the change is listed as
advisory.

## Output

`report.md`, `result.json` (the same content, structured, with cost) and
`verdict` are written to the directory named on the last line of stderr, or to
`--out DIR`.

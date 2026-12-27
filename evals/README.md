# evals

Measures whether each pillar finds what it should, and compares models.

## Layout

One case per pillar. Each case is a small synthetic repository and one change to it.

```
cases/<pillar>/
  base/           repository before the change
  head/           repository after the change
  pr.json         title and body: what the change claims
  expected.json   planted defects, traps, and the pillar's correct call
```

The diff is generated from `base/` and `head/`; there is no patch file to maintain.

## Run

```
python3 run.py                              # all cases, default model
python3 run.py --models default,haiku       # compare models
python3 run.py --cases quality --repeat 3   # consistency of one case
python3 run.py --out DIR --reuse            # re-score saved results, no model calls
```

Each run reviews a case with only its own pillar: one pillar agent plus the final check.

## What is scored

| Column | Meaning |
|---|---|
| verdict | the pillar's call against `expected.json` |
| caught | planted defects reported as blocking and confirmed by the final check |
| false blockers | confirmed blocking findings that match no planted defect |
| traps hit | false blockers that landed on code planted to look wrong but be right |
| cost, secs | as reported by the Claude CLI |

Below the table, each planted defect that was not cleanly caught is listed as `missed`, `advisory` (reported but not blocking), `dismissed` (the final check refuted it), or `caught under a different check`.

Matching is by file and line (within 2 lines). No model judges the output.

## Grow a case

1. Edit files under `head/` to plant one more defect or trap.
2. Add it to `expected.json` with the file, the line range in `head/`, and the check id (or a list of acceptable ids).
3. Run that case.

A defect that can be reported at more than one place takes an `alt` list of extra locations.

All case data is synthetic: reserved example domains, no real names, no real services.

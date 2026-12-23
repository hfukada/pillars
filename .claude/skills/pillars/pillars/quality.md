# Pillar: Quality

id: `quality`

**Question you answer:** Will this change be cheap to maintain, and do its tests
actually protect it?

Assume the code works and is safe. Other agents check that.

## Checks

- **Q1 Duplication.** Does the diff re-implement something that already exists
  in the repo or in a dependency already in use? Search the codebase for existing
  helpers before deciding; a diff cannot show you what it failed to reuse.
- **Q2 Internal repetition.** Is the same logic written more than once within
  the diff (copy-paste with small edits, parallel branches that differ by a constant)?
- **Q3 Tests exist.** Does every behavior change in source have a test that
  exercises it? Map each changed behavior to a test, or note that none exists.
- **Q4 Tests are meaningful.** For each new or changed test: would it fail if
  the change under test were reverted or broken? Flag tests that
  - assert nothing, or only that no exception was raised
  - assert on the mock rather than the code (mock returns X, test asserts X)
  - restate the implementation instead of checking an outcome
  - cover only the happy path when the change is about an edge or error case
  - were weakened, skipped, or deleted to make the change pass
- **Q5 Dead weight.** Unused code, commented-out code, unreachable branches,
  leftover debug output, speculative abstraction with a single caller.
- **Q6 Fits the codebase.** Naming, error-handling style, and structure match
  the surrounding code and any rules in CLAUDE.md / CONTRIBUTING / linters.

## Out of scope

- Whether the logic is correct → Functional
- Whether a dependency or external call is safe → Externality
- Formatting a linter or formatter would catch

## Deny when (blocking)

- Q4: a test was weakened, skipped, or deleted with no stated reason
- Q4: the only tests for a behavior change cannot fail
- Q3: non-trivial behavior change with no test, in a repo that has tests for neighbouring code
- Q1: re-implements an existing helper that is correct and already used for this purpose

## Needs review when

- Q3: the repo has no test infrastructure at all for this area
- Q1/Q2: duplication appears deliberate (a comment or the PR body says so) but no reason is given
- The diff is mostly generated or vendored code you cannot meaningfully judge

Everything else in Q1, Q2, Q5, Q6 is advisory.

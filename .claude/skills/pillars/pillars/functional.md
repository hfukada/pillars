# Pillar: Functional

id: `functional`

**Question you answer:** Does the code do what it says it does?

"What it says" has four sources. Collect them before reading the implementation,
so the claims are fixed before you see how they were attempted:

1. PR title and body / commit messages
2. Names: functions, variables, flags, endpoints, config keys
3. Docstrings, comments, README and doc changes in the diff
4. Test names and descriptions

## Checks

- **F1 Claims list.** Write down each distinct claim from the sources above as
  a testable statement ("retries up to 3 times", "returns [] when user has no
  orders"). This list is part of your output, in the F1 note.
- **F2 Each claim is implemented.** Trace every claim to the code that fulfils
  it. Flag claims with no implementation, or partial implementation
  (handles the create path but not update).
- **F3 Nothing unclaimed.** Behavior changes in the diff that no claim covers:
  silent default changes, drive-by edits, a "refactor" that changes results.
- **F4 Correct on the edges.** Walk each changed code path with: empty, null/
  missing, zero, one, many, boundary (off-by-one), duplicate, oversized, and
  malformed input. Follow the error path as carefully as the success path.
- **F5 Correct in context.** Read callers and callees outside the diff. Do all
  callers satisfy new preconditions? Did a signature, return shape, or thrown
  error change under someone who still expects the old one?
- **F6 State and ordering.** Concurrency, re-entrancy, partial failure midway
  through a multi-step write, ordering assumptions, cache invalidation,
  resources not released on the error path.
- **F7 Names and docs tell the truth.** A function named `validate_x` that also
  mutates; a comment describing the old behavior; a doc that promises more
  than the code delivers.
- **F8 It holds together.** By reading, since you cannot run anything: every
  name the change imports or calls exists, call sites match the signatures
  they call, and the syntax is valid for the language version in use.

## Out of scope

- Whether tests are well written → Quality (you only use them as claims and as evidence)
- Dependency safety, security, data exposure, API compatibility for consumers → Externality
- Whether the feature is a good idea

## Deny when (blocking)

- F2: a stated claim is not implemented, or is contradicted by the code
- F4/F5/F6: a concrete input or state produces a wrong result, crash, hang, or corrupted data
- F5: a caller outside the diff is broken by the change
- F8: the change references something that does not exist, or calls it with the wrong shape
- F3: an unclaimed change alters behavior for existing users

## Needs review when

- Intent is `unstated` or too vague to yield claims — you can check for bugs but not for "does what it says"
- F2: claim and code disagree and you cannot tell which one is wrong
- F6: correctness depends on runtime facts you cannot see (load, deployment order, data shape in production)
- F8: correctness cannot be established by reading alone (generated code, dynamic dispatch you cannot trace)
- F3: an unclaimed change looks intentional and harmless

F7 is advisory unless the misleading name or doc would cause a caller to misuse the code.

# pillars

Multi-layer agent code review. Point it at a PR or diff; get **APPROVE**, **DENY**, or **NEEDS REVIEW**.

## Pillars

| Pillar | Question |
|---|---|
| Quality | Is it cheap to maintain, and do the tests protect it? |
| Externality | What comes in from outside, what goes out, and is each safe? Includes: no real personal data in tests and examples. |
| Functional | Does the code do what it says it does? |

## How it runs

`review.py` is a plain script. Only two steps call a model.

| Step | Done by |
|---|---|
| Scope: resolve the target to a diff + manifest | code |
| One agent per pillar, all started at once, isolated processes | model |
| One final agent tries to refute every blocking finding, marks duplicates | model |
| Verdict: any deny → DENY; else any needs_review → NEEDS REVIEW; else APPROVE | code |
| Report | code |

Agents can read files and nothing else. There is no orchestrating agent: prompts are built from `prompts/` and `pillars/`, and the verdict and report are computed.

## Report

- Line 1: the overall call
- A table: one row per pillar — its call and the single strongest reason
- Top items: at most 5 blocking findings / human questions
- One collapsed `<details>` section per pillar: every check, all findings with evidence, dismissed findings

## Use as a GitHub Action

Not released yet: there is no version tag, so `@main` is the only ref and it can change without notice.

Copy [`examples/pillars.yml`](examples/pillars.yml) to `.github/workflows/` in the target repo and add an `ANTHROPIC_API_KEY` secret (or `CLAUDE_CODE_OAUTH_TOKEN`, passed as `claude-code-oauth-token`).

```yaml
- uses: actions/checkout@v4        # base branch, for surrounding code
  with: { persist-credentials: false }
- uses: hfukada/pillars@main
  with:
    anthropic-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
```

| Input | Default | |
|---|---|---|
| `anthropic-api-key` | one of these two | Anthropic API key; seen only by the review step |
| `claude-code-oauth-token` | one of these two | Claude subscription token from `claude setup-token` |
| `github-token` | `github.token` | needs `pull-requests: write` to comment |
| `pr` | triggering PR | PR number |
| `only` | all | e.g. `functional,quality` |
| `model` | Claude Code default | pillar agents |
| `verify-model` | same as `model` | final check agent |
| `max-budget-usd` | none | hitting the cap yields NEEDS REVIEW |
| `comment` | `true` | one comment, updated in place on re-runs |
| `fail-on` | `deny` | `deny`, `deny,needs-review`, or `none` |
| `claude-code-version` | `2.1.357` | pinned CLI version |

Outputs: `verdict`, `report` (path). The report is also written to the job summary.

### Safety model

- The action never checks out or runs PR code; it reads the diff through the API.
- Reviewing agents get Read, Grep, Glob only — no shell, no network, no GitHub token.
- The skill and pillar definitions load from this action's pinned ref, so a PR cannot edit its own reviewer.
- Project settings and hooks in the reviewed repo are ignored (`claude --restricted`).
- A failed or partial run reports NEEDS REVIEW, never APPROVE.
- Prompt injection is mitigated, not eliminated. Treat the verdict as advisory before making it a required check.

## Use as a Claude Code skill (cheapest)

```
/pillars 123                 # GitHub PR
/pillars main..feature       # range
/pillars                     # working tree vs main
/pillars 123 --only functional,quality
```

Runs in your own Claude Code session: no API key, no CI.

### Install

```
git clone https://github.com/hfukada/pillars && ./pillars/install.sh
```

or without keeping a clone:

```
curl -fsSL https://raw.githubusercontent.com/hfukada/pillars/main/install.sh | bash
```

| | |
|---|---|
| `./install.sh` | for you, in every repo (`~/.claude/skills/pillars`) |
| `./install.sh --project [dir]` | copies into one repo's `.claude/skills/` so the team can commit it |
| `./install.sh --uninstall` | remove (add `--project [dir]` for a project install) |

`/pillars <PR number>` needs the `gh` CLI; local diffs and ranges do not.

## Run the script directly

```
python3 .claude/skills/pillars/review.py main..feature --out /tmp/p
python3 .claude/skills/pillars/review.py --ci /tmp/p      # /tmp/p already holds pr.json and diff.patch
# writes report.md, result.json and verdict into the directory
```

## Add a pillar

Drop a file in `.claude/skills/pillars/pillars/` with: `id:` line, question, checks as `- **X1 Title.** …`, out of scope, deny-when, needs-review-when. The script picks it up; no other change is needed.

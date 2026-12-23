#!/usr/bin/env bash
# Run the pillars review headless over a pre-fetched PR.
#
#   review.sh <work-dir>
#
# <work-dir> must contain pr.json and diff.patch. Writes report.md and verdict
# (APPROVE | DENY | NEEDS REVIEW) into it. Always exits 0 unless misused: a
# failed run is reported as NEEDS REVIEW, never as an approval.
#
# Env: PILLARS_ONLY, PILLARS_MODEL, PILLARS_MAX_BUDGET_USD (all optional).
# The reviewing process gets no shell, no network tools and no GitHub token.
set -uo pipefail

work=${1:?usage: review.sh <work-dir>}
work=$(cd "$work" && pwd)
skill=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.claude/skills/pillars" && pwd)

for f in pr.json diff.patch; do
  [ -s "$work/$f" ] || { echo "missing or empty $work/$f" >&2; exit 2; }
done

args="--ci $work"
[ -n "${PILLARS_ONLY:-}" ] && args="$args --only $PILLARS_ONLY"

cat > "$work/prompt.txt" <<EOF
Read $skill/SKILL.md and follow it exactly. Pillar files are in $skill/pillars/.
Where it says \$ARGUMENTS, use: $args
EOF

cmd=(claude -p
  --restricted --strict-mcp-config
  --tools "Read,Grep,Glob,Agent"
  --allowedTools "Read,Grep,Glob,Agent"
  --add-dir "$skill" --add-dir "$work"
  --output-format json)
[ -n "${PILLARS_MODEL:-}" ] && cmd+=(--model "$PILLARS_MODEL")
[ -n "${PILLARS_MAX_BUDGET_USD:-}" ] && cmd+=(--max-budget-usd "$PILLARS_MAX_BUDGET_USD")

"${cmd[@]}" < "$work/prompt.txt" > "$work/result.json" 2> "$work/stderr.log"
status=$?

jq -r '.result // empty' "$work/result.json" > "$work/report.md" 2>/dev/null

# Drop anything the model wrote before the heading, then read the verdict.
if grep -qE '^# Pillars: (APPROVE|DENY|NEEDS REVIEW)[[:space:]]*$' "$work/report.md"; then
  sed -i -n '/^# Pillars: /,$p' "$work/report.md"
  verdict=$(head -n1 "$work/report.md" | sed -E 's/^# Pillars: //; s/[[:space:]]*$//')
else
  verdict=""
fi

if [ "$status" -ne 0 ] || [ -z "$verdict" ]; then
  verdict="NEEDS REVIEW"
  {
    echo "# Pillars: NEEDS REVIEW"
    echo
    echo "The review did not complete (exit $status), so no call was made."
    echo
    echo "<details><summary>Run output</summary>"
    echo
    echo '```'
    { jq -r '.result // .error // empty' "$work/result.json" 2>/dev/null; cat "$work/stderr.log"; } | tail -c 4000 | sed 's/```/` ` `/g'
    echo '```'
    echo
    echo "</details>"
  } > "$work/report.md"
fi

printf '%s\n' "$verdict" > "$work/verdict"
echo "pillars verdict: $verdict"

#!/usr/bin/env bash
# Raise a data alert: one open GitHub issue per workflow, commented on each new failure instead of opening duplicates.
# Usage (inside GitHub Actions, with GH_TOKEN set and issues: write):  scripts/alert.sh "<what failed>"
# The repository is public: say which step failed and link the run; never put data rows, tokens or env values here.
set -euo pipefail
what="${1:?say what failed}"
title="Data alert: ${GITHUB_WORKFLOW}"
run="${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
body="$(date -u +%FT%TZ) on \`${GITHUB_REF_NAME}\`: ${what}

Run log: ${run}

Close this issue once it is fixed; the next failure opens a new one."
{ echo "### Data alert"; echo "$what"; echo; echo "Run: $run"; } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
open=$(gh issue list --repo "$GITHUB_REPOSITORY" --state open --search "\"$title\" in:title" --json number,title \
        --jq "map(select(.title == \"$title\")) | .[0].number // empty")
if [ -n "$open" ]; then
  gh issue comment "$open" --repo "$GITHUB_REPOSITORY" --body "$body"
  echo "alert added to issue #$open"
else
  gh issue create --repo "$GITHUB_REPOSITORY" --title "$title" --body "$body"
fi

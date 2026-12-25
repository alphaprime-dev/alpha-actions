#!/usr/bin/env bash
set -euo pipefail

event_name=${GITHUB_EVENT_NAME:-}
ref=${GITHUB_REF:-}
repo=${GITHUB_REPOSITORY:-}
sha=${GITHUB_SHA:-}
server_url=${GITHUB_SERVER_URL:-https://github.com}
workflow=${WORKFLOW:-test.yaml}
job_name=${JOB_NAME:-test}
step_name=${STEP_NAME:-test}

if [[ "$event_name" != push || "$ref" != refs/tags/* ]]; then
  echo false
  exit 0
fi

if [[ -z "$repo" || ! "$sha" =~ ^[0-9a-f]{40}$ || -z "$workflow" || -z "$job_name" || -z "$step_name" ]]; then
  echo false
  exit 0
fi

api="repos/$repo/actions"
query="branch=main&event=push&head_sha=$sha&per_page=1"
run_id=$(
  gh api "$api/workflows/$workflow/runs?$query" 2>/dev/null \
    | jq -r '.workflow_runs[0] | select(.conclusion == "success") | .id // empty' 2>/dev/null
) || run_id=""

if [[ -z "$run_id" ]]; then
  echo false
  exit 0
fi

if gh api --paginate "$api/runs/$run_id/jobs" 2>/dev/null \
  | jq -r --arg job "$job_name" --arg step "$step_name" '
      .jobs[]
      | select(.name == $job and .conclusion == "success")
      | .steps[]
      | select(.name == $step)
      | .conclusion // empty
    ' 2>/dev/null \
  | grep -qx success; then
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    echo "Reused [main full suite]($server_url/$repo/actions/runs/$run_id)" >> "$GITHUB_STEP_SUMMARY"
  fi
  echo true
else
  echo false
fi

#!/usr/bin/env bash
set -euo pipefail

cache_key=${CACHE_KEY:-}
seed=${SEED:-false}
cached=${CACHED:-false}
source_dirs=()
invalid_source_dir=false
while IFS= read -r dir; do
  [[ "$dir" =~ [^[:space:]] ]] || continue
  dir=${dir%/}
  if [[ "$dir" =~ ^[a-zA-Z0-9_-]+(/[a-zA-Z0-9_-]+)*$ ]]; then
    source_dirs+=("$dir")
  else
    invalid_source_dir=true
  fi
done <<< "${SOURCE_DIRECTORY:-}"
pr_base_sha=${PR_BASE_SHA:-}

testmon_sha=${cache_key##*-}
# Git interprets ** across directories and * within one path component.
paths=()
while IFS= read -r pattern; do
  [[ "$pattern" =~ [^[:space:]] ]] && paths+=(":(top,glob)$pattern")
done <<< "${FORCE_FULL_PATHS:-}"
ignore_args=()
while IFS= read -r pattern; do
  [[ "$pattern" =~ [^[:space:]] ]] && ignore_args+=(":(top,exclude,glob)$pattern")
done <<< "${IGNORE_PATHS:-}"
max_drift_files=${MAX_DRIFT_FILES:-0}

finish() {
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    printf '### pytest: %s\n%s\n' "$1" "$2" >> "$GITHUB_STEP_SUMMARY"
  fi
  echo "$1"
  exit 0
}

fallback=full
if [[ "${REFRESH:-false}" == true ]]; then
  if [[ "$cached" == true ]]; then
    if [[ ! -s .testmondata ]] || ! sha256sum --check --status .testmondata.sha256; then
      echo "::error::Invalid exact baseline. Delete cache $cache_key before retrying." >&2
      exit 1
    fi
    [[ "$seed" != true ]] || finish cached "Exact baseline already cached"
    finish full "Exact baseline already cached"
  fi
  fallback=seed
fi
if [[ "$seed" == true && "${REFRESH:-false}" != true ]]; then
  [[ "$cached" != true ]] || finish cached "Exact baseline already cached"
  finish seed "Collect a new baseline from the full suite"
fi

[[ -n "$pr_base_sha" ]] || finish "$fallback" "No PR base"
[[ "$testmon_sha" =~ ^[0-9a-f]{40}$ && -s .testmondata ]] || finish "$fallback" "No compatible cache"
[[ "$invalid_source_dir" == false && ${#source_dirs[@]} -gt 0 && ${#paths[@]} -gt 0 ]] ||
  finish "$fallback" "Missing or invalid path policy"
if [[ ! "$pr_base_sha" =~ ^[0-9a-f]{40}$ ]] ||
   ! git merge-base --is-ancestor "$testmon_sha" "$pr_base_sha" ||
   ! git merge-base --is-ancestor "$pr_base_sha" HEAD; then
  finish "$fallback" "Cached commit is outside the comparison history"
fi
sha256sum --check --status .testmondata.sha256 || finish "$fallback" "Invalid cache checksum"
git diff --quiet --no-renames "$testmon_sha" HEAD -- "${paths[@]}" ||
  finish "$fallback" "Change matches force-full-paths"

if (( ${#ignore_args[@]} > 0 )); then
  changes=$(git diff --no-renames --name-status "$testmon_sha" HEAD -- . "${ignore_args[@]}") ||
    finish "$fallback" "Cannot read changed paths"
else
  changes=$(git diff --no-renames --name-status "$testmon_sha" HEAD) ||
    finish "$fallback" "Cannot read changed paths"
fi
if [[ -z "$changes" ]]; then
  if [[ "${REFRESH:-false}" == true ]]; then
    [[ "$seed" != true ]] || finish cached "Compatible baseline $testmon_sha retained"
    finish full "Compatible baseline $testmon_sha retained"
  fi
  if (( ${#ignore_args[@]} > 0 )) && ! git diff --quiet --no-renames "$testmon_sha" HEAD; then
    finish cached "Only ignored paths changed"
  fi
  finish "$fallback" "No changed paths"
fi
changed_count=0
while IFS=$'\t' read -r status file; do
  ((changed_count += 1))
  if [[ "$status" == M || ("${ALLOW_ADDED_SOURCE:-false}" == true && "$status" == A && "$file" != */__init__.py) ]]; then
    matched_source=false
    for dir in "${source_dirs[@]}"; do
      if [[ "$file" =~ ^$dir/[-a-zA-Z0-9_/]+[.]py$ ]]; then
        matched_source=true
        break
      fi
    done
    [[ "$matched_source" == false ]] || continue
  fi
  if [[ "${INCLUDE_TESTS:-false}" == true && "$status" =~ ^[AM]$ &&
        "$file" =~ ^tests/([-a-zA-Z0-9_]+/)*test_[-a-zA-Z0-9_]+[.]py$ ]]; then
    continue
  fi
  finish "$fallback" "Unsupported file type or change outside selectable paths"
done <<< "$changes"
if [[ "${REFRESH:-false}" == true ]]; then
  if [[ "$max_drift_files" =~ ^[1-9][0-9]*$ ]] && (( changed_count >= max_drift_files )); then
    finish "$fallback" "Baseline drift exceeded ($changed_count >= $max_drift_files files)"
  fi
  [[ "$seed" != true ]] || finish cached "Compatible baseline $testmon_sha retained"
  finish full "Compatible baseline $testmon_sha retained"
fi
finish selective "Using cached baseline $testmon_sha"

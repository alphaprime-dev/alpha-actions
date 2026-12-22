#!/usr/bin/env bash
set -euo pipefail

cache_key=${CACHE_KEY:-}
seed=${SEED:-false}
cached=${CACHED:-false}
source_dir=${SOURCE_DIRECTORY:-}
source_dir=${source_dir%/}
pr_base_sha=${PR_BASE_SHA:-}

testmon_sha=${cache_key##*-}
# Git interprets ** across directories and * within one path component.
paths=()
while IFS= read -r pattern; do
  [[ "$pattern" =~ [^[:space:]] ]] && paths+=(":(top,glob)$pattern")
done <<< "${FORCE_FULL_PATHS:-}"

if [[ "$seed" == true ]]; then
  if [[ "$cached" == true ]]; then
    echo cached
  else
    echo seed
  fi
elif [[ "$testmon_sha" =~ ^[0-9a-f]{40}$ && -s .testmondata ]] &&
     [[ "$source_dir" =~ ^[a-zA-Z0-9_-]+(/[a-zA-Z0-9_-]+)*$ ]] &&
     [[ "$pr_base_sha" =~ ^[0-9a-f]{40}$ ]] &&
     git merge-base --is-ancestor "$testmon_sha" "$pr_base_sha" &&
     git merge-base --is-ancestor "$pr_base_sha" HEAD &&
     files=$(git diff --no-renames --name-only "$testmon_sha" HEAD) &&
     git diff --quiet --no-renames --diff-filter=ACDRTUXB "$testmon_sha" HEAD &&
     [[ -n "$files" ]] &&
     ! grep -Evq "^$source_dir/[-a-zA-Z0-9_/]+[.]py$" <<< "$files" &&
     (( ${#paths[@]} > 0 )) &&
     git diff --quiet --no-renames "$testmon_sha" HEAD -- "${paths[@]}" &&
     sha256sum --check --status .testmondata.sha256; then
  echo selective
else
  echo full
fi

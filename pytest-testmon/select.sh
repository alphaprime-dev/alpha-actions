#!/usr/bin/env bash
set -euo pipefail

baseline_key=${BASELINE_KEY:-}
seed=${SEED:-false}
cached=${CACHED:-false}
source_dir=${SOURCE_DIRECTORY:-}
source_dir=${source_dir%/}
pr_base=${PR_BASE:-}

baseline=${baseline_key##*-}
if [[ "$seed" == true ]]; then
  if [[ "$cached" == true ]]; then
    echo cached
  else
    echo seed
  fi
elif [[ "$baseline" =~ ^[0-9a-f]{40}$ && -s .testmondata ]] &&
     [[ "$source_dir" =~ ^[a-zA-Z0-9_-]+(/[a-zA-Z0-9_-]+)*$ ]] &&
     git merge-base --is-ancestor "$baseline" "$pr_base" &&
     git merge-base --is-ancestor "$pr_base" HEAD &&
     files=$(git diff --no-renames --name-only "$baseline" HEAD) &&
     git diff --quiet --no-renames --diff-filter=ACDRTUXB "$baseline" HEAD &&
     [[ -n "$files" ]] &&
     ! grep -Evq "^$source_dir/[-a-zA-Z0-9_/]+[.]py$" <<< "$files" &&
     ! grep -Eiq '(fixture|schema|/dtos?(/|\.py$)|migration|alembic|config|setting|conftest|__init__|contract|/orm(/|\.py$)|/models?(/|\.)|/data/|/resources?/)' <<< "$files" &&
     sha256sum --check --status .testmondata.sha256; then
  echo selective
else
  echo full
fi

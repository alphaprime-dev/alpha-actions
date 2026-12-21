#!/usr/bin/env bash
set -euo pipefail

baseline=${BASELINE_KEY##*-}
if [[ "$SEED" == true ]]; then
  if [[ "$CACHED" == true ]]; then
    echo cached
  else
    echo seed
  fi
elif [[ "$baseline" =~ ^[0-9a-f]{40}$ && -s .testmondata ]] &&
     [[ "$SOURCE_DIRECTORY" =~ ^[a-zA-Z0-9_/-]+$ ]] &&
     git merge-base --is-ancestor "$baseline" "$PR_BASE" &&
     git merge-base --is-ancestor "$PR_BASE" HEAD &&
     files=$(git diff --no-renames --name-only "$baseline" HEAD) &&
     git diff --quiet --no-renames --diff-filter=ACDRTUXB "$baseline" HEAD &&
     [[ -n "$files" ]] &&
     ! grep -Evq "^$SOURCE_DIRECTORY/[-a-zA-Z0-9_/]+[.]py$" <<< "$files" &&
     ! grep -Eiq '(fixture|schema|/dtos?(/|\.py$)|migration|alembic|config|setting|conftest|__init__|contract|/orm\.py|/models?(/|\.)|/data/|/resources?/)' <<< "$files" &&
     sha256sum --check --status .testmondata.sha256; then
  echo selective
else
  echo full
fi

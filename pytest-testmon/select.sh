#!/usr/bin/env bash
set -euo pipefail

main() {
  case "$GITHUB_EVENT_NAME:$GITHUB_REF" in
    schedule:refs/heads/main) mode=seed ;;
    push:refs/heads/main) mode=update ;;
    pull_request:refs/pull/*)
      [[ "$GITHUB_BASE_REF" == main ]] || full "PR does not target main"
      mode=selective
      ;;
    *) full "Full suite for this event" ;;
  esac

  [[ -n "$CACHE_PREFIX" && -n "$TESTMON_PYTHON" ]] || full "Python runtime unavailable"
  if [[ "$mode" != selective && "$(git rev-parse HEAD)" != "$GITHUB_SHA" ]]; then
    full "Checkout does not match the main commit"
  fi

  local suffix=${CACHE_KEY#"$CACHE_PREFIX"}
  local sha=${suffix%%-*}
  if [[ "$mode" == seed ]]; then
    reason="Scheduled baseline rebuild"
  elif ! reason=$(check_baseline "$suffix" "$sha"); then
    [[ "$mode" == update ]] || full "$reason"
    mode=seed
  fi

  if ! uv pip install --no-config --python "$TESTMON_PYTHON" --target "$RUNNER_TEMP/testmon" \
    --no-deps pytest-testmon==2.4.2 coverage==7.14.1; then
    echo "::warning::Cannot install pytest-testmon. Running the full suite."
    full "testmon installation failed"
  fi

  case "$mode" in
    selective) option=--testmon-nocollect ;;
    update) option=--testmon ;;
    seed)
      rm -f .testmondata .testmondata.sha256 .testmondata-wal .testmondata-shm
      option=--testmon-noselect
      ;;
  esac

  if [[ "$mode" != seed ]]; then
    echo "baseline=$sha" >> "$GITHUB_OUTPUT"
  fi
  if [[ "$mode" != selective ]]; then
    # Cache entries are immutable, so each run attempt needs a unique key even for the same commit.
    echo "key=$CACHE_PREFIX$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" >> "$GITHUB_OUTPUT"
  fi
  echo "PYTHONPATH=$RUNNER_TEMP/testmon${PYTHONPATH:+:$PYTHONPATH}" >> "$GITHUB_ENV"
  echo "PYTEST_ADDOPTS=${PYTEST_ADDOPTS:+$PYTEST_ADDOPTS }$option" >> "$GITHUB_ENV"
  report "$mode" "$reason"
}

full() {
  report full "$1"
  exit 0
}

report() {
  echo "mode=$1" >> "$GITHUB_OUTPUT"
  printf '### pytest: %s\n%s\n' "$1" "$2" >> "$GITHUB_STEP_SUMMARY"
}

check_baseline() {
  local base=$GITHUB_SHA suffix=$1 sha=$2 pattern
  local paths=()
  if [[ -z "$CACHE_KEY" ]]; then
    echo "No matching cache"
    return 1
  fi
  if [[ "$suffix" == "$CACHE_KEY" || ! "$suffix" =~ ^[0-9a-f]{40}-[0-9]+-[0-9]+$ ]]; then
    echo "Invalid cache key"
    return 1
  fi
  if [[ ! -s .testmondata || ! -s .testmondata.sha256 ]] ||
      ! sha256sum --check --status .testmondata.sha256; then
    echo "Missing baseline or invalid checksum"
    return 1
  fi
  if [[ "$mode" == selective ]]; then
    base=${PR_BASE_SHA:-}
    if [[ "$GITHUB_REF" == refs/pull/*/merge && "$(git rev-parse HEAD)" == "$GITHUB_SHA" ]]; then
      base=$(git rev-parse --verify HEAD^1) || base=""
    fi
  fi
  if [[ ! "$base" =~ ^[0-9a-f]{40}$ ]] ||
      ! git merge-base --is-ancestor "$sha" "$base" || ! git merge-base --is-ancestor "$base" HEAD; then
    echo "Baseline $sha is outside the available history"
    return 1
  fi
  while IFS= read -r pattern; do
    [[ "$pattern" =~ [^[:space:]] ]] && paths+=(":(top,glob)$pattern")
  done <<< "${FORCE_FULL_PATHS:-}"
  if (( ${#paths[@]} )) && ! git diff --quiet --no-renames "$sha" HEAD -- "${paths[@]}"; then
    echo "Forced paths changed or could not be compared against $sha"
    return 1
  fi
  echo "Baseline $sha"
}

main

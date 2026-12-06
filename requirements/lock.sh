#!/usr/bin/env bash
# Lock files: exact versions + sha256 of every download, so a build installs the same bytes every time.
#   bash requirements/lock.sh          regenerate after changing dependencies in pyproject.toml
#   bash requirements/lock.sh --check  fail if a lock file no longer matches pyproject.toml (CI runs this)
# Run with Python 3.12 (the version in the Docker images) and pip-tools installed (it is in the dev extra).
# Dependabot updates these files on its own; this is only for hand-made dependency changes.
set -euo pipefail
cd "$(dirname "$0")/.."
check=${1:-}
lock() {  # lock <output> [--extra X ...]
  out=$1; shift
  target=$out
  if [ "$check" = "--check" ]; then target=$(mktemp); cp "$out" "$target"; fi
  pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --build-deps-for=wheel \
    "$@" --output-file="$target" pyproject.toml
  if [ "$check" = "--check" ]; then
    # Compare without the header comment (it names the output file, which differs here).
    if ! diff -u <(grep -v '^#' "$out") <(grep -v '^#' "$target") >/dev/null 2>&1; then
      echo "$out is out of date: run bash requirements/lock.sh and commit the result" >&2; exit 1
    fi
  fi
}
lock requirements/scraper.txt
lock requirements/dashboard.txt --extra dashboard
lock requirements/dev.txt --extra dashboard --extra dev
echo "lock files OK"

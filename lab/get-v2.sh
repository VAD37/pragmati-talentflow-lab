#!/usr/bin/env bash
# Get the release/v2 branch the product team wants shipped today.
# Uses the branch from GitHub if your repo has it, otherwise rebuilds it from releases/v2.mbox.
set -euo pipefail
cd "$(dirname "$0")/.."

if git show-ref --verify --quiet refs/heads/release/v2; then
  echo "release/v2 already exists locally"; exit 0
fi
if git ls-remote --exit-code --heads origin release/v2 >/dev/null 2>&1; then
  git fetch -q origin release/v2:release/v2
  echo "fetched release/v2 from origin"; exit 0
fi

base=$(git rev-list --max-parents=0 HEAD | tail -1)
current=$(git rev-parse --abbrev-ref HEAD)
git checkout -q -b release/v2 "$base"
git -c user.name="Pragmati Product" -c user.email="product@pragmati.example" am -q --3way releases/v2.mbox
git checkout -q "$current"
echo "created release/v2 from releases/v2.mbox (based on the original v1 commit)"
git log --oneline -3 release/v2

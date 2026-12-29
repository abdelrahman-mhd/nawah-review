#!/usr/bin/env bash
# Create (if missing) and push nawah-core using a token from the environment.
# Usage: GITHUB_TOKEN=... GITHUB_USER=... ./scripts/push_github.sh [repo-name]
# The token is never printed; it is passed to git through a temporary credential file.
set -euo pipefail
REPO="${1:-nawah-core}"
: "${GITHUB_TOKEN:?set GITHUB_TOKEN}"
: "${GITHUB_USER:?set GITHUB_USER}"
API="https://api.github.com"

status=$(curl -s -o /tmp/repo.json -w '%{http_code}' -H "Authorization: Bearer $GITHUB_TOKEN" \
  -H "Accept: application/vnd.github+json" "$API/repos/$GITHUB_USER/$REPO")
if [ "$status" = "404" ]; then
  code=$(curl -s -o /tmp/repo-create.json -w '%{http_code}' -X POST "$API/user/repos" \
    -H "Authorization: Bearer $GITHUB_TOKEN" -H "Accept: application/vnd.github+json" \
    -d "{\"name\":\"$REPO\",\"private\":true,\"description\":\"NAWAH accounting engine (v2)\",\"has_issues\":true,\"has_wiki\":false}")
  echo "create: $code"
  [ "$code" = "201" ] || { cat /tmp/repo-create.json; exit 1; }
else
  echo "repo exists: $status"
fi

cd "$(dirname "$0")/.."
git remote remove origin 2>/dev/null || true
git remote add origin "https://github.com/$GITHUB_USER/$REPO.git"
export GIT_ASKPASS=/bin/true
git -c credential.helper= -c http.extraHeader="Authorization: Bearer $GITHUB_TOKEN" push -u origin main
echo "pushed: $(git rev-parse --short HEAD) $(git rev-list --count HEAD) commits"

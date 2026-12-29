#!/usr/bin/env bash
# Restore a NAWAH dump into a NEW database, never over production.
# Usage: ./scripts/restore.sh <dump-file> <new-db-name>
set -euo pipefail

DUMP="${1:?usage: restore.sh <dump-file> <new-db-name>}"
NEW_DB="${2:?usage: restore.sh <dump-file> <new-db-name>}"

if [ "$NEW_DB" = "${DB_NAME:-}" ]; then
  echo "refusing to restore over the live database ($NEW_DB)" >&2
  exit 1
fi

pg_restore --list "$DUMP" > /dev/null
createdb "$NEW_DB"
pg_restore --no-owner --dbname "$NEW_DB" "$DUMP"
echo "restored into $NEW_DB — now run: manage.py check_consistency"

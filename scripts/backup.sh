#!/usr/bin/env bash
# Nightly database backup for NAWAH. Usage: ./scripts/backup.sh [target-dir]
set -euo pipefail

TARGET="${1:-/var/backups/nawah}"
STAMP="$(date +%Y-%m-%d-%H%M)"
FILE="$TARGET/nawah-$STAMP.dump"

mkdir -p "$TARGET"
: "${DB_NAME:?set DB_NAME}"
pg_dump -Fc -f "$FILE" "$DB_NAME"

# A backup that cannot be read is not a backup.
pg_restore --list "$FILE" > /dev/null
echo "backup ok: $FILE ($(du -h "$FILE" | cut -f1))"

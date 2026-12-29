#!/usr/bin/env sh
# Container entrypoint: migrate, optionally seed, then hand over to the server.
set -e

# PII keys: from the environment; generated for throwaway demo containers only.
if [ -z "${NAWAH_PII_KEY:-}" ] || [ -z "${NAWAH_PII_INDEX_KEY:-}" ]; then
  eval "$(python - <<'PYEOF'
import base64, os
print("export NAWAH_PII_KEY=" + base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="))
print("export NAWAH_PII_INDEX_KEY=" + base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="))
PYEOF
)"
  echo "WARNING: generated temporary PII keys for this container. Set NAWAH_PII_KEY and NAWAH_PII_INDEX_KEY from a secret store before real data."
fi

python manage.py migrate --noinput

if [ "${SEED_DEMO:-0}" = "1" ]; then
  python manage.py seed_demo
fi

exec "$@"

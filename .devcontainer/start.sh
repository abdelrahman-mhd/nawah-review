#!/usr/bin/env bash
# تشغيل بوصلة تلقائيًا: PostgreSQL محلي بلا sudo، ثم migrate، بيانات تجريبية مرة واحدة، ثم السيرفر.
set -u
cd "$(dirname "$0")/../backend" || exit 1
export PATH="/usr/lib/postgresql/17/bin:/usr/lib/postgresql/16/bin:/usr/lib/postgresql/15/bin:$PATH"
# PII keys: generated once per environment and kept outside the repo (~/.bosla-env)
ENVFILE="${HOME}/.bosla-env"
[ -f "$ENVFILE" ] && . "$ENVFILE"
if [ -z "${NAWAH_PII_KEY:-}" ] || [ -z "${NAWAH_PII_INDEX_KEY:-}" ]; then
  python3 - "$ENVFILE" <<'PYEOF'
import base64, os, sys
path = sys.argv[1]
lines = [l for l in open(path).read().splitlines() if l.strip()] if os.path.exists(path) else []
have = {l.split("=", 1)[0] for l in lines if "=" in l}
for name in ("NAWAH_PII_KEY", "NAWAH_PII_INDEX_KEY"):
    if name not in have:
        lines.append(name + "=" + base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="))
open(path, "w").write("\n".join(lines) + "\n")
PYEOF
  . "$ENVFILE"
fi
export NAWAH_PII_KEY NAWAH_PII_INDEX_KEY

DATA="${HOME}/.bosla-pg"
PORT=5433

if ! pg_isready -h 127.0.0.1 -p $PORT >/dev/null 2>&1; then
  if [ ! -d "$DATA" ]; then
    initdb -D "$DATA" -U nawah --auth=trust >/tmp/pg-init.log 2>&1 || exit 1
  fi
  pg_ctl -D "$DATA" -o "-p $PORT -k /tmp -c listen_addresses=127.0.0.1" -l /tmp/pg.log start >/dev/null 2>&1
  for i in $(seq 1 30); do pg_isready -h 127.0.0.1 -p $PORT >/dev/null 2>&1 && break; sleep 1; done
fi

createdb -h 127.0.0.1 -p $PORT -U nawah nawah >/dev/null 2>&1 || true

python manage.py migrate --noinput || exit 1

if ! python -c "
import django; django.setup()
from apps.core.models import Company
raise SystemExit(0 if Company.objects.exists() else 1)
" 2>/dev/null; then
  python manage.py loaddata ../nawah-demo-seed.json >/dev/null 2>&1 || true
fi

# أصل CSRF الدقيق لهذه النسخة (Codespaces يمرر اسم الكودسبيس ونطاق التمرير)
if [ -n "${CODESPACE_NAME:-}" ] && [ -n "${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-}" ]; then
  export CSRF_TRUSTED_ORIGINS="https://${CODESPACE_NAME}-8000.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}"
fi

pkill -f "manage.py runserver" >/dev/null 2>&1
setsid nohup python manage.py runserver 0.0.0.0:8000 --insecure > /tmp/bosla.log 2>&1 &
for i in $(seq 1 40); do
  sleep 1
  curl -fsS http://127.0.0.1:8000/healthz/ >/dev/null 2>&1 && break
done
echo "✅ بوصلة شغالة على المنفذ 8000 — افتح المنفذ 8000 من تبويب PORTS"

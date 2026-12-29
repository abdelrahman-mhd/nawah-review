"""حالة النظام: قراءة فقط — اتصال، هجرات، صندوق صادر، تدقيق، فترات، وملفات."""
import os
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone


def _database():
    started = time.monotonic()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return {"ok": True, "ms": round((time.monotonic() - started) * 1000, 1), "error": ""}
    except Exception as error:  # السطح يجب أن يفتح حتى لو القاعدة وقعت
        return {"ok": False, "ms": None, "error": str(error)[:200]}


def _pending_migrations():
    from django.db.migrations.executor import MigrationExecutor

    try:
        executor = MigrationExecutor(connection)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        return [f"{migration.app_label}.{migration.name}" for migration, backwards in plan if not backwards]
    except Exception as error:
        return [f"تعذر الحساب: {str(error)[:120]}"]


def _media():
    root = Path(str(settings.MEDIA_ROOT))
    if not root.exists():
        return {"exists": False, "files": 0, "mb": 0.0, "path": str(root)}
    files = size = 0
    for path in root.rglob("*"):
        if path.is_file():
            files += 1
            try:
                size += path.stat().st_size
            except OSError:
                continue
    return {"exists": True, "files": files, "mb": round(size / (1024 * 1024), 2), "path": str(root)}


def _version():
    for candidate in (Path(str(settings.BASE_DIR)).parent / "VERSION", Path(str(settings.BASE_DIR)) / "VERSION"):
        if candidate.exists():
            return candidate.read_text(encoding="utf-8").strip()[:40]
    return os.environ.get("NAWAH_VERSION", "dev")


def system_status(company):
    from apps.core.models import AccountingPeriod, AuditLog, OutboxEvent

    now = timezone.now()
    outbox = OutboxEvent.objects.filter(company=company)
    pending = outbox.filter(processed_at__isnull=True)
    oldest = pending.order_by("created_at").values_list("created_at", flat=True).first()
    periods = {row["status"]: row["count"]
               for row in AccountingPeriod.objects.filter(company=company)
               .values("status").annotate(count=__import__("django.db.models", fromlist=["Count"]).Count("id"))}
    return {
        "database": _database(),
        "pending_migrations": _pending_migrations(),
        "outbox": {
            "pending": pending.count(),
            "failed": pending.filter(attempts__gt=0).count(),
            "oldest_minutes": int((now - oldest).total_seconds() // 60) if oldest else None,
            "last_error": pending.exclude(last_error="").order_by("-id").values_list("last_error", flat=True).first() or "",
        },
        "audit": {
            "last_24h": AuditLog.objects.filter(company=company, created_at__gte=now - timedelta(days=1)).count(),
            "denied_24h": AuditLog.objects.filter(company=company, action="permission.denied",
                                                  created_at__gte=now - timedelta(days=1)).count(),
        },
        "periods": periods,
        "media": _media(),
        "version": _version(),
        "checked_at": now,
    }

"""يعالج دفعة من صندوق الصادر: قفل صفوف، إعادة محاولة أسّية، وحد أقصى للمحاولات.

التشغيل الآمن مرتين في نفس الوقت: كل صف يُقفل بـ`select_for_update(skip_locked=True)`
داخل معاملة قصيرة، فالعامل الثاني يتخطى الصفوف المشغولة بدل أن ينتظرها.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import OutboxEvent
from apps.core.outbox import handler_for

MAX_BACKOFF_SECONDS = 3600


class Command(BaseCommand):
    help = "يعالج الأحداث غير المعالجة في صندوق الصادر"

    def add_arguments(self, parser):
        parser.add_argument("--batch", type=int, default=100, help="أقصى عدد أحداث في التشغيل")
        parser.add_argument("--max-attempts", type=int, default=5, help="أقصى عدد محاولات للحدث")
        parser.add_argument("--dry-run", action="store_true", help="يعرض ما سيعالجه فقط")

    def handle(self, *args, **options):
        batch = max(1, options["batch"])
        max_attempts = max(1, options["max_attempts"])
        dry_run = options["dry_run"]
        now = timezone.now()

        candidates = (OutboxEvent.objects
                      .filter(processed_at__isnull=True, attempts__lt=max_attempts)
                      .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
                      .order_by("created_at"))
        if dry_run:
            rows = list(candidates.values("id", "event_type", "attempts")[:batch])
            self.stdout.write(f"سيعالج {len(rows)} حدثًا: " +
                              ", ".join(f"{row['event_type']}#{row['id']}" for row in rows[:10]))
            return

        done = failed = skipped = 0
        for _ in range(batch):
            with transaction.atomic():
                event = (OutboxEvent.objects.select_for_update(skip_locked=True)
                         .filter(processed_at__isnull=True, attempts__lt=max_attempts)
                         .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=timezone.now()))
                         .order_by("created_at").first())
                if event is None:
                    break
                handler = handler_for(event.event_type)
                if handler is None:
                    event.processed_at = timezone.now()
                    event.last_error = "لا معالج مسجّل لهذا النوع — تم التخطي"
                    event.save(update_fields=["processed_at", "last_error"])
                    skipped += 1
                    continue
                try:
                    handler(event)
                except Exception as error:  # أي فشل يُسجَّل ويعيد المحاولة لاحقًا
                    event.attempts += 1
                    event.last_error = str(error)[:500]
                    backoff = min(2 ** event.attempts, MAX_BACKOFF_SECONDS)
                    event.next_attempt_at = timezone.now() + timedelta(seconds=backoff)
                    event.save(update_fields=["attempts", "last_error", "next_attempt_at"])
                    failed += 1
                else:
                    event.processed_at = timezone.now()
                    event.last_error = ""
                    event.next_attempt_at = None
                    event.save(update_fields=["processed_at", "last_error", "next_attempt_at"])
                    done += 1

        self.stdout.write(f"تم: {done} · فشل: {failed} · متخطّى: {skipped}")

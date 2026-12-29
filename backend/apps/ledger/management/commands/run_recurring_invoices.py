"""إصدار الفواتير المتكررة المستحقة — يُشغَّل من cron/مجدول يوميًا."""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.ledger.recurring import run_due


class Command(BaseCommand):
    help = "يصدر الفواتير المتكررة المستحقة حتى اليوم (آمن للتشغيل المتكرر)."

    def add_arguments(self, parser):
        parser.add_argument("--date", help="تاريخ التشغيل (YYYY-MM-DD)، افتراضيًا اليوم.")

    def handle(self, *args, **options):
        from datetime import date

        today = date.fromisoformat(options["date"]) if options.get("date") else timezone.localdate()
        issued = run_due(today=today)
        for recurring, invoice in issued:
            self.stdout.write(f"{recurring.name}: {invoice.doc_number} ({invoice.grand_total})")
        self.stdout.write(self.style.SUCCESS(f"أُصدرت {len(issued)} فاتورة."))

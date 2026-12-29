"""Nightly consistency check: python manage.py check_consistency."""
from django.core.management.base import BaseCommand

from apps.ledger.consistency import check_all


class Command(BaseCommand):
    help = "Run the accounting consistency invariants and exit non-zero on drift."

    def handle(self, *args, **options):
        report = check_all()
        failures = 0
        for company, results in report.items():
            for result in results:
                status = "OK" if result["ok"] else "FAIL"
                if not result["ok"]:
                    failures += 1
                self.stdout.write(f"[{status}] {company} — {result['name']}: {result['detail']}")
        if failures:
            raise SystemExit(f"{failures} فحص/فحوص فشلت")
        self.stdout.write(self.style.SUCCESS("كل الفحوص نجحت"))

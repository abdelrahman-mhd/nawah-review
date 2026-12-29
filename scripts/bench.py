"""Measure the heavy reports against a seeded database (dev tool).

    python scripts/bench.py [--repeat 3]
"""
import statistics
import sys
import time
from datetime import date

import django

django.setup()

from apps.core.models import Company  # noqa: E402
from apps.ledger.aging import aging  # noqa: E402
from apps.ledger.cashflow import cash_flow  # noqa: E402
from apps.ledger.reports import sales_report  # noqa: E402
from apps.ledger.services import trial_balance  # noqa: E402

repeat = 3
if "--repeat" in sys.argv:
    repeat = int(sys.argv[sys.argv.index("--repeat") + 1])

company = Company.objects.order_by("id").last()
if company is None:
    sys.exit("no company found; run seed_volume first")

CASES = {
    "trial_balance (full year)": lambda: trial_balance(company, date(2026, 1, 1), date(2026, 12, 31)),
    "cash_flow (full year)": lambda: cash_flow(company, date(2026, 1, 1), date(2026, 12, 31)),
    "aging": lambda: aging(company),
    "sales_report": lambda: sales_report(company),
}

print(f"company={company.name_ar} id={company.id}")
for label, fn in CASES.items():
    times = []
    for _ in range(repeat):
        started = time.perf_counter()
        fn()
        times.append((time.perf_counter() - started) * 1000)
    print(f"{label:32s} median={statistics.median(times):8.1f} ms  max={max(times):8.1f} ms")

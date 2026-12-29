"""Seed a company with realistic volume, for stability and performance checks.

Provenance: original code. Development tool only: it posts through the real
services (so every invariant still holds), which makes it slow but honest.

    python manage.py seed_volume --invoices 1000 --journals 500
"""
import random
import time
from datetime import date, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.coa_eg import seed_chart
from apps.accounts.models import Account
from apps.core.models import AccountingPeriod, AuditChain, Company, FiscalYear
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment

NAMES = [
    "مؤسسة الدلتا", "شركة الوفاء", "مؤسسة النور", "شركة الأمل", "مخازن الشرق",
    "تجارة القاهرة", "شركة سينا", "مؤسسة الصفا", "شركة الرياض", "موردو الجيزة",
]


class Command(BaseCommand):
    help = "Post a large, realistic batch of invoices, receipts and journals."

    def add_arguments(self, parser):
        parser.add_argument("--invoices", type=int, default=1000)
        parser.add_argument("--journals", type=int, default=500)
        parser.add_argument("--payments", type=int, default=600)
        parser.add_argument("--company", default="شركة الأحمال التجريبية")
        parser.add_argument("--year", type=int, default=2026)

    def handle(self, *args, **options):
        random.seed(7)
        started = time.perf_counter()
        company = Company.objects.filter(name_ar=options["company"]).first()
        if company is None:
            company = Company.objects.create(name_ar=options["company"])
            chart = seed_chart(company, Account)
            company.round_off_account = chart["5199"]
            company.retained_earnings_account = chart["3102"]
            company.save(update_fields=["round_off_account", "retained_earnings_account"])
            FiscalYear.objects.create(company=company, name=str(options["year"]),
                                      start_date=date(options["year"], 1, 1),
                                      end_date=date(options["year"], 12, 31))
            for month in range(1, 13):
                start = date(options["year"], month, 1)
                end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
                AccountingPeriod.objects.create(company=company, name=f"{options['year']}-{month:02d}",
                                                start_date=start, end_date=end)
            AuditChain.objects.get_or_create(scope_type="company", company=company)

        invoices = []
        with transaction.atomic():
            for index in range(options["invoices"]):
                when = date(options["year"], 1, 1) + timedelta(days=index % 360)
                invoice = create_invoice(
                    company, customer_name=random.choice(NAMES), posting_date=when,
                    lines=[{"description": f"بند {index % 25}", "quantity": str((index % 4) + 1),
                            "unit_price": str(250 + (index % 40) * 25)}],
                )
                post_invoice(invoice)
                invoices.append(invoice)
        created_invoices = time.perf_counter()

        with transaction.atomic():
            for index in range(min(options["payments"], len(invoices))):
                invoice = invoices[index * 3 % len(invoices)]
                if invoice.status != "posted":
                    continue
                try:
                    post_payment(company, posting_date=invoice.posting_date + timedelta(days=3),
                                 amount=invoice.grand_total, kind="receipt",
                                 party_name=invoice.customer_name, invoice=invoice)
                except Exception:  # a paid invoice cannot be paid twice
                    continue
        paid = time.perf_counter()

        cash = Account.objects.filter(company=company, account_type="cash", is_group=False).first()
        expense = Account.objects.filter(company=company, code="5108").first()
        from apps.ledger.services import GLLine, post_voucher

        with transaction.atomic():
            for index in range(options["journals"]):
                when = date(options["year"], 1, 1) + timedelta(days=index % 360)
                post_voucher(
                    company=company, voucher_type="Journal Entry", voucher_id=f"VOL-{index}",
                    posting_date=when,
                    lines=[GLLine(account_id=expense.id, debit=Decimal("100")),
                           GLLine(account_id=cash.id, credit=Decimal("100"))],
                    permission=None,
                )
        finished = time.perf_counter()

        self.stdout.write(self.style.SUCCESS(
            f"company={company.id} invoices={len(invoices)} "
            f"invoices_s={created_invoices - started:.1f} payments_s={paid - created_invoices:.1f} "
            f"journals_s={finished - paid:.1f} total_s={finished - started:.1f}"
        ))

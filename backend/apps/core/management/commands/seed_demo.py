"""Seed a demo company so the engine can be tried in one command.

Usage: python manage.py seed_demo [--email you@example.com] [--password ...]
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from apps.accounts.coa_eg import seed_chart
from apps.accounts.models import Account
from apps.core.models import AccountingPeriod, AuditChain, Company, FiscalYear, Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment


class Command(BaseCommand):
    help = "Create a demo company with a chart of accounts, invoices and a receipt."

    def add_arguments(self, parser):
        parser.add_argument("--email", default="demo@nawah.local")
        parser.add_argument("--password", default="DemoPass123!")

    def handle(self, *args, **options):
        User = get_user_model()
        user, created = User.objects.get_or_create(
            username=options["email"], defaults={"email": options["email"]}
        )
        user.set_password(options["password"])
        user.save()

        if Company.objects.filter(memberships__user=user).exists():
            self.stdout.write(self.style.WARNING("الحساب عنده شركة بالفعل — لم يُنشأ شيء جديد."))
            return

        company = Company.objects.create(name_ar="شركة النيل للتجارة")
        chart = seed_chart(company, Account)
        company.round_off_account = chart.get("5199")
        company.retained_earnings_account = chart.get("3102")
        company.save(update_fields=["round_off_account", "retained_earnings_account"])

        year = date.today().year
        FiscalYear.objects.create(company=company, name=str(year),
                                  start_date=date(year, 1, 1), end_date=date(year, 12, 31))
        for month in range(1, 13):
            start = date(year, month, 1)
            end = date(year + (month == 12), (month % 12) + 1, 1)
            AccountingPeriod.objects.create(company=company, name=f"{year}-{month:02d}",
                                            start_date=start, end_date=end)
        AuditChain.objects.get_or_create(scope_type="company", company=company)
        Membership.objects.create(user=user, company=company, role="owner")

        sales = create_invoice(
            company, customer_name="مؤسسة الدلتا", posting_date=date(year, 12, 20),
            lines=[{"description": "توريد أجهزة", "quantity": "3", "unit_price": "1000"}],
            actor=user,
        )
        post_invoice(sales, actor=user)
        purchase = create_invoice(
            company, customer_name="مورد الأمل", posting_date=date(year, 12, 21),
            lines=[{"description": "مواد خام", "quantity": "10", "unit_price": "100"}],
            kind="purchase", actor=user,
        )
        post_invoice(purchase, actor=user)
        post_payment(company, posting_date=date(year, 12, 24), amount=sales.grand_total,
                     party_name="مؤسسة الدلتا", invoice=sales, actor=user)

        from apps.stock.models import Item, Warehouse
        from apps.stock.services import receive

        store = Warehouse.objects.create(company=company, name="المخزن الرئيسي", is_default=True)
        for code, name, qty, rate in (("SKU-100", "شاشة ٢٤ بوصة", "12", "4200"),
                                      ("SKU-200", "كيبورد ميكانيكي", "40", "850")):
            item = Item.objects.create(company=company, code=code, name=name)
            receive(company, item=item, warehouse=store, qty=qty, rate=rate,
                    posting_date=date(year, 12, 18), remarks="رصيد افتتاحي")

        self.stdout.write(self.style.SUCCESS(
            f"تم تجهيز «{company.name_ar}» — {Account.objects.filter(company=company).count()} حساب، "
            f"فاتورة بيع {sales.doc_number}، فاتورة شراء {purchase.doc_number}. الدخول: {options['email']}"
        ))

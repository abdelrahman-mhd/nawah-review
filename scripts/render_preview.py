"""Render the Phase-0 screens to standalone HTML for visual review.

Dev tool only: it drives the Django test client against a throwaway database,
inlines static/css/app.css, and writes files to the directory given as argv[1].
"""
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

import django  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.test import Client  # noqa: E402

from apps.accounts.models import Account  # noqa: E402
from apps.core.models import Company  # noqa: E402
from apps.ledger.models import JournalEntry  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/preview")
OUT.mkdir(parents=True, exist_ok=True)
CSS = (Path(__file__).resolve().parent.parent / "backend" / "static" / "css" / "app.css").read_text()

User = get_user_model()
user, _ = User.objects.get_or_create(username="demo@nawah.local", defaults={"email": "demo@nawah.local"})
user.set_password("DemoPass123!")
user.save()

client = Client()
client.force_login(user)

if not Company.objects.exists():
    client.post("/company/new/", {"name_ar": "شركة النيل للتجارة", "currency_code": "EGP"})

company = Company.objects.first()
if not JournalEntry.objects.exists():
    cash = Account.objects.filter(company=company, account_type="cash", is_group=False).first()
    income = Account.objects.filter(company=company, root_type="income", is_group=False).first()
    expense = Account.objects.filter(company=company, root_type="expense", is_group=False).first()
    bank = Account.objects.filter(company=company, account_type="bank", is_group=False).first()
    for notes, rows in (
        ("مبيعات نقدية — ورشة النيل", [(cash, "18500", "0"), (income, "0", "18500")]),
        ("سداد إيجار المكتب", [(expense, "7000", "0"), (bank, "0", "7000")]),
    ):
        payload = {"posting_date": "2026-12-28", "notes": notes,
                   "account[]": [str(a.id) for a, _, _ in rows],
                   "debit[]": [d for _, d, _ in rows], "credit[]": [c for _, _, c in rows],
                   "description[]": [notes] * len(rows)}
        client.post("/journal/new/", payload)
    for journal in JournalEntry.objects.filter(status="draft"):
        client.post(f"/journal/{journal.id}/post/")
    # leave one draft so both badge states appear
    cash = Account.objects.filter(company=company, account_type="cash", is_group=False).first()
    income = Account.objects.filter(company=company, root_type="income", is_group=False).first()
    client.post("/journal/new/", {"posting_date": "2026-12-28", "notes": "قيد مسودة للمراجعة",
                                  "account[]": [str(cash.id), str(income.id)],
                                  "debit[]": ["950", "0"], "credit[]": ["0", "950"],
                                  "description[]": ["خزينة", "إيراد"]})

cash_for_statement = Account.objects.filter(
    company=company, account_type="cash", is_group=False
).first()

from apps.ledger.models import Invoice  # noqa: E402

if not Invoice.objects.exists():
    client.post("/invoices/new/", {"posting_date_text": "20/12/2026", "posting_date": "2026-12-20",
                                   "customer_name": "مؤسسة الدلتا",
                                   "description[]": ["توريد أجهزة"],
                                   "quantity[]": ["3"], "unit_price[]": ["1000"]})
    client.post("/invoices/new/", {"posting_date_text": "22/12/2026", "posting_date": "2026-12-22",
                                   "customer_name": "شركة الوفاء",
                                   "description[]": ["صيانة سنوية"],
                                   "quantity[]": ["1"], "unit_price[]": ["4500"]})
    first = Invoice.objects.order_by("id").first()
    client.post(f"/invoices/{first.id}/post/")

from apps.ledger.models import Payment  # noqa: E402

if not Payment.objects.exists():
    first_invoice = Invoice.objects.filter(status="posted").first()
    if first_invoice:
        client.post("/payments/new/", {"kind": "receipt", "posting_date_text": "24/12/2026",
                                       "posting_date": "2026-12-24", "party_name": "مؤسسة الدلتا",
                                       "amount": "3420", "invoice_id": str(first_invoice.id)})

first_invoice = Invoice.objects.order_by("id").first()

pages = {
    "stock_list": "/stock/",
    "invoice_print": f"/invoices/{first_invoice.id}/" if first_invoice else "/invoices/",
    "payment_list": "/payments/",
    "invoice_list": "/invoices/",
    "invoice_form": "/invoices/new/",
    "dashboard": "/",
    "journal_list": "/journal/",
    "journal_form": "/journal/new/",
    "trial_balance": "/reports/trial-balance/",
    "account_statement": f"/accounts/{cash_for_statement.id}/statement/",
    "cash_flow": "/reports/cash-flow/",
}

from apps.ledger.models import BankStatement  # noqa: E402

bank_account = Account.objects.filter(company=company, account_type="bank", is_group=False).first()
if bank_account and not BankStatement.objects.exists():
    client.post("/bank/new/", {
        "bank_account": str(bank_account.id), "name": "كشف ديسمبر",
        "period_start": "01/12/2026", "period_end": "31/12/2026",
        "opening_balance": "0", "closing_balance": "-3635",
        "lines": "24/12/2026 | تحصيل من مؤسسة الدلتا | 3420\n"
                 "28/12/2026 | شيك إيجار المكتب | -7000\n"
                 "31/12/2026 | مصاريف بنكية | -55",
    })
statement = BankStatement.objects.order_by("-id").first()
if statement:
    pages["bank_statement"] = f"/bank/{statement.pk}/"
pages["bank_list"] = "/bank/"

from apps.payroll.models import Employee, PayrollRun  # noqa: E402

if not Employee.objects.filter(company=company).exists():
    for code, name, job, basic, housing, transport in (
        ("E-01", "أحمد محمود", "محاسب أول", "8000", "1000", "500"),
        ("E-02", "سارة علي", "محاسبة", "6000", "500", "400"),
        ("E-03", "محمد فتحي", "أمين مخزن", "4500", "0", "300"),
    ):
        client.post("/employees/", {"code": code, "full_name": name, "job_title": job,
                                    "hire_date": "01/03/2025", "basic_salary": basic,
                                    "housing_allowance": housing, "transport_allowance": transport,
                                    "other_allowance": "0", "insured": "on"})
    client.post("/payroll/new/", {"name": "رواتب ديسمبر ٢٠٢٦",
                                  "period_start": "01/12/2026", "period_end": "31/12/2026"})
    run = PayrollRun.objects.filter(company=company).order_by("-id").first()
    if run:
        client.post(f"/payroll/{run.pk}/post/")
run = PayrollRun.objects.filter(company=company).order_by("-id").first()
pages["employees"] = "/employees/"
pages["payroll_runs"] = "/payroll/"
pages["payroll_report"] = "/reports/payroll/"
if run:
    pages["payroll_run"] = f"/payroll/{run.pk}/"

from apps.einvoicing.models import EtaProfile  # noqa: E402
from apps.ledger.models import Invoice  # noqa: E402

client.get("/")
session_company_id = client.session.get("company_id") or company.id
eta_company = Company.objects.get(pk=session_company_id)
if not EtaProfile.objects.filter(company=eta_company, is_active=True).exists():
    client.post("/e-invoicing/", {
        "tax_registration_number": "10201020102", "activity_code": "9478", "branch_id": "0",
        "governate": "القاهرة", "region_city": "مدينة نصر", "street": "شارع مصطفى النحاس",
        "building_number": "17", "environment": "sandbox", "is_active": "on",
    })
    for invoice in Invoice.objects.filter(company=eta_company, kind="sales", posting__isnull=False)[:2]:
        EtaProfile.objects.get_or_create(company=invoice.company, defaults={
            "tax_registration_number": "10201020102", "activity_code": "9478",
            "branch_id": "0", "governate": "القاهرة", "region_city": "مدينة نصر",
            "street": "شارع مصطفى النحاس", "building_number": "17", "is_active": True,
        })
        client.post(f"/e-invoicing/prepare/{invoice.id}/")
    from apps.einvoicing.models import EtaDocument
    for document in EtaDocument.objects.all()[:1]:
        client.post(f"/e-invoicing/submit/{document.id}/")
pages["eta"] = "/e-invoicing/"
pages["mfa_setup"] = "/security/mfa/"

for name, url in pages.items():
    response = client.get(url)
    html = response.content.decode()
    html = re.sub(r'<link[^>]*app\.css[^>]*>', f"<style>{CSS}</style>", html)
    (OUT / f"{name}.html").write_text(html)
    print(name, response.status_code, len(html))

anon = Client()
for name, url in (("login", "/login/"), ("register", "/register/"), ("company_form", "/company/new/")):
    response = anon.get(url)
    print(name, response.status_code)

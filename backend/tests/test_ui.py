"""End-to-end through the web layer: register, create company, journal, post, report."""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Account
from apps.core.models import Company, Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import GLEntry, Invoice, JournalEntry, Payment
from apps.ledger.services import trial_balance

from .factories import make_user


class WebFlowTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_register_creates_user_and_redirects_to_company_form(self):
        response = self.client.post(reverse("register"), {
            "username": "new@example.com",
            "password1": "Str0ngPass!23",
            "password2": "Str0ngPass!23",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("company_create"))

    def test_company_creation_seeds_chart_and_membership(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("company_create"), {
            "name_ar": "مؤسسة النيل",
            "currency_code": "EGP",
            "fiscal_year_start_month": "1",
        })
        self.assertEqual(response.status_code, 302)
        company = Company.objects.get(name_ar="مؤسسة النيل")
        self.assertGreaterEqual(Account.objects.filter(company=company).count(), 40)
        self.assertTrue(Membership.objects.filter(user=self.user, company=company, role="owner").exists())
        self.assertIsNotNone(company.round_off_account)

    def test_journal_created_then_posted_then_balanced(self):
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة الويب", "currency_code": "EGP"})
        company = Company.objects.get(name_ar="شركة الويب")
        cash = Account.objects.filter(company=company, account_type="cash", is_group=False).first()
        income = Account.objects.filter(company=company, root_type="income", is_group=False).first()

        response = self.client.post(reverse("journal_create"), {
            "posting_date": "2026-12-28",
            "notes": "إيراد خدمات",
            "account[]": [str(cash.id), str(income.id)],
            "debit[]": ["1200", "0"],
            "credit[]": ["0", "1200"],
            "description[]": ["خزينة", "إيراد"],
        })
        self.assertEqual(response.status_code, 302)
        journal = JournalEntry.objects.get(company=company)
        self.assertEqual(journal.lines.count(), 2)

        response = self.client.post(reverse("journal_post", args=[journal.id]))
        self.assertEqual(response.status_code, 302)
        journal.refresh_from_db()
        self.assertEqual(journal.status, "posted")
        self.assertEqual(GLEntry.objects.filter(company=company).count(), 2)

        report = trial_balance(company)
        self.assertTrue(report["balanced"])
        self.assertEqual(report["total_debit"], Decimal("1200.0000"))

        page = self.client.get(reverse("trial_balance"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "متوازن")

    def test_journal_accepts_egyptian_date_format(self):
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة التاريخ"})
        company = Company.objects.get(name_ar="شركة التاريخ")
        cash = Account.objects.filter(company=company, account_type="cash", is_group=False).first()
        income = Account.objects.filter(company=company, root_type="income", is_group=False).first()

        response = self.client.post(reverse("journal_create"), {
            "posting_date_text": "28/12/2026",
            "posting_date": "2026-12-28",
            "notes": "قيد بتاريخ مصري",
            "account[]": [str(cash.id), str(income.id)],
            "debit[]": ["500", "0"],
            "credit[]": ["0", "500"],
            "description[]": ["خزينة", "إيراد"],
        })
        self.assertEqual(response.status_code, 302)
        journal = JournalEntry.objects.get(company=company)
        self.assertEqual(journal.posting_date, date(2026, 12, 28))

    def test_invalid_egyptian_date_is_refused(self):
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة تاريخ خاطئ"})
        response = self.client.post(reverse("journal_create"), {
            "posting_date_text": "31/02/2026",
            "notes": "تاريخ مستحيل",
            "account[]": ["", ""],
            "debit[]": ["0", "0"],
            "credit[]": ["0", "0"],
            "description[]": ["", ""],
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تاريخ الترحيل غير صحيح")
        self.assertFalse(JournalEntry.objects.filter(notes="تاريخ مستحيل").exists())

    def test_invoice_created_and_posted_through_the_web(self):
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة الفواتير"})
        company = Company.objects.get(name_ar="شركة الفواتير")

        response = self.client.post(reverse("invoice_create"), {
            "posting_date_text": "20/12/2026",
            "posting_date": "2026-12-20",
            "customer_name": "مؤسسة الدلتا",
            "description[]": ["توريد أجهزة"],
            "quantity[]": ["3"],
            "unit_price[]": ["1000"],
        })
        self.assertEqual(response.status_code, 302)
        invoice = Invoice.objects.get(company=company)
        self.assertEqual(invoice.grand_total, Decimal("3420.0000"))

        self.client.post(reverse("invoice_post", args=[invoice.id]))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(invoice.doc_number, "INV-2026-000001")
        self.assertEqual(GLEntry.objects.filter(company=company).count(), 3)

    def test_receipt_posted_through_the_web(self):
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة السندات"})
        company = Company.objects.get(name_ar="شركة السندات")
        invoice = create_invoice(
            company, customer_name="عميل نقدي", posting_date=date(2026, 12, 20),
            lines=[{"description": "خدمة", "quantity": "1", "unit_price": "1000"}],
        )
        post_invoice(invoice)

        response = self.client.post(reverse("payment_create"), {
            "kind": "receipt",
            "posting_date_text": "20/12/2026",
            "posting_date": "2026-12-20",
            "party_name": "عميل نقدي",
            "amount": "1140",
            "invoice_id": str(invoice.id),
        })
        self.assertEqual(response.status_code, 302)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "paid")
        self.assertTrue(Payment.objects.filter(company=company, kind="receipt").exists())

        page = self.client.get(reverse("payment_list"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "سند قبض")

    def test_invoice_print_page_shows_arabic_totals(self):
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة الطباعة"})
        company = Company.objects.get(name_ar="شركة الطباعة")
        invoice = create_invoice(
            company, customer_name="مؤسسة الدلتا", posting_date=date(2026, 12, 20),
            lines=[{"description": "توريد أجهزة", "quantity": "3", "unit_price": "1000"}],
        )
        post_invoice(invoice)
        page = self.client.get(reverse("invoice_detail", args=[invoice.id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, invoice.doc_number)
        self.assertContains(page, "3,420.00")
        self.assertContains(page, "ضريبة القيمة المضافة")
        self.assertContains(page, 'dir="rtl"')

    def test_dashboard_renders_arabic_rtl(self):
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة الواجهة"})
        page = self.client.get(reverse("dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "شركة الواجهة")
        self.assertContains(page, 'dir="rtl"')

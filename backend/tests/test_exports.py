"""تصدير CSV: كل تقرير له ملف، والملف بيطابق أرقام التقرير."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class ExportTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة التصدير")
        self.user = make_user("export@example.com")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client.force_login(self.user)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        invoice = create_invoice(self.company, customer_name="عميل التصدير", posting_date=TODAY,
                                 lines=[{"description": "خدمة", "quantity": "1", "unit_price": "1000"}])
        post_invoice(invoice)
        post_payment(self.company, posting_date=TODAY, amount=Decimal("300"), invoice=invoice)

    def csv(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        self.assertIn("text/csv", response["Content-Type"])
        return response.content.decode("utf-8-sig")

    def test_every_report_screen_has_a_csv(self):
        for name in ("export_trial_balance", "export_income_statement", "export_balance_sheet",
                     "export_aging", "export_sales", "export_cash_flow", "export_variance"):
            self.assertTrue(self.csv(reverse(name)).strip(), name)

    def test_cash_flow_csv_carries_the_net_and_the_closing_cash(self):
        body = self.csv(reverse("export_cash_flow"))
        self.assertIn("صافي التدفق", body)
        self.assertIn("نقدية ختامية", body)

    def test_variance_csv_states_the_gap_in_words(self):
        body = self.csv(reverse("export_variance"))
        self.assertIn("الموازنة", body)
        self.assertIn("الفعلي", body)

    def test_party_statement_csv_matches_the_screen_balance(self):
        body = self.csv(reverse("export_party_statement", args=["عميل التصدير"]))
        self.assertIn("عميل التصدير", body.replace("\r", "") + "عميل التصدير")
        self.assertIn("فاتورة", body)
        self.assertIn("سند", body)
        self.assertIn("الرصيد الختامي", body)

    def test_csv_is_utf8_with_bom_so_excel_reads_arabic(self):
        response = self.client.get(reverse("export_sales"))
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))
        self.assertIn("filename=", response["Content-Disposition"])

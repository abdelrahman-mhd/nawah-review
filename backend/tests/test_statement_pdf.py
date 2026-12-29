"""المهمة ١٦: كشف حساب بفترة ومجاميع صحيحة وتصدير CSV وإرسال."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership
from apps.ledger.aging import party_statement
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Invoice
from apps.ledger.payments import post_payment
from apps.parties.models import Party

from .factories import make_company, make_user


class StatementTotalsTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.customer = Party.objects.create(company=self.company, name="عميل الكشف",
                                             kind="customer", credit_limit=Decimal("0"))
        self.jan = create_invoice(self.company, customer_name="عميل الكشف", kind="sales",
                                  posting_date=date(2026, 1, 10), party=self.customer,
                                  lines=[{"description": "بضاعة", "quantity": 1,
                                          "unit_price": 1000}])
        post_invoice(self.jan)
        self.mar = create_invoice(self.company, customer_name="عميل الكشف", kind="sales",
                                  posting_date=date(2026, 3, 5), party=self.customer,
                                  lines=[{"description": "بضاعة", "quantity": 1,
                                          "unit_price": 500}])
        post_invoice(self.mar)
        post_payment(self.company, kind="receipt", party_name="عميل الكشف",
                     amount=Decimal("300"), posting_date=date(2026, 3, 20),
                     invoice=self.mar)

    def test_full_statement_totals_match_the_rows(self):
        statement = party_statement(self.company, "عميل الكشف")
        self.assertEqual(statement["opening"], Decimal("0"))
        self.assertEqual(statement["total_debit"], Decimal("1710.0000"))
        self.assertEqual(statement["total_credit"], Decimal("300.0000"))
        self.assertEqual(statement["closing"], Decimal("1410.0000"))
        self.assertEqual(statement["balance"], statement["closing"])
        self.assertTrue(statement["reconciles"])

    def test_range_moves_earlier_movement_to_the_opening_balance(self):
        statement = party_statement(self.company, "عميل الكشف",
                                    date_from=date(2026, 3, 1), date_to=date(2026, 3, 31))
        self.assertEqual(statement["opening"], Decimal("1140.0000"))
        self.assertEqual(statement["total_debit"], Decimal("570.0000"))
        self.assertEqual(statement["total_credit"], Decimal("300.0000"))
        self.assertEqual(statement["closing"], Decimal("1410.0000"))
        self.assertEqual(len(statement["entries"]), 2)

    def test_running_balance_of_the_last_row_equals_the_closing(self):
        statement = party_statement(self.company, "عميل الكشف",
                                    date_from=date(2026, 2, 1))
        self.assertEqual(statement["entries"][-1]["balance"], statement["closing"])
        running = statement["opening"]
        for row in statement["entries"]:
            running += row["debit"] - row["credit"]
            self.assertEqual(row["balance"], running)


class StatementPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        self.company, self.chart = make_company()
        self.user = make_user("st-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")
        self.customer = Party.objects.create(company=self.company, name="شركة النور",
                                             kind="customer", credit_limit=Decimal("0"),
                                             email="customer@example.com")
        invoice = create_invoice(self.company, customer_name="شركة النور", kind="sales",
                                 posting_date=date(2026, 5, 4), party=self.customer,
                                 lines=[{"description": "خدمة", "quantity": 1,
                                         "unit_price": 2500}])
        post_invoice(invoice)
        self.url = "/parties/شركة النور/statement/"

    def test_page_shows_opening_period_totals_and_closing(self):
        page = self.client.get(self.url, {"from": "01/05/2026", "to": "31/05/2026"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "رصيد افتتاحي")
        self.assertContains(page, "إجمالي مدين الفترة")
        self.assertContains(page, "2,850.00")
        self.assertTrue(page.context["statement"]["reconciles"])

    def test_csv_export_has_headers_and_the_totals_row(self):
        response = self.client.get(self.url, {"format": "csv"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        body = response.content.decode("utf-8")
        self.assertIn("البيان", body)
        self.assertIn("رصيد افتتاحي", body)
        self.assertIn("إجمالي الفترة", body)
        self.assertIn("2850.0000", body)

    def test_bad_date_is_refused_without_crashing(self):
        response = self.client.get(self.url, {"from": "32/13/2026"})
        self.assertEqual(response.status_code, 302)

    def test_send_link_is_offered_when_the_party_has_an_email(self):
        page = self.client.get(self.url)
        self.assertContains(page, "mailto:customer@example.com")

    def test_print_button_is_wired_to_the_shared_printer(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'id="print-btn"')

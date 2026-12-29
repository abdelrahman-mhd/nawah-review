"""Sales report totals, grouping and date filter."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.reports import sales_report
from apps.ledger.returns import return_invoice

from .factories import make_company


class SalesReportTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        first = create_invoice(self.company, customer_name="مؤسسة الدلتا",
                               posting_date=date(2026, 12, 20),
                               lines=[{"description": "توريد", "quantity": "1", "unit_price": "1000"}])
        post_invoice(first)
        second = create_invoice(self.company, customer_name="شركة الوفاء",
                                posting_date=date(2026, 11, 10),
                                lines=[{"description": "صيانة", "quantity": "1", "unit_price": "500"}])
        post_invoice(second)
        return_invoice(first, amount=Decimal("570"), posting_date=date(2026, 12, 25))

    def test_totals_cover_sales_and_returns(self):
        report = sales_report(self.company)
        self.assertEqual(report["totals"]["count"], 2)
        self.assertEqual(report["totals"]["net"], Decimal("1500.0000"))
        self.assertEqual(report["totals"]["vat"], Decimal("210.0000"))
        self.assertEqual(report["totals"]["returned"], Decimal("570.0000"))

    def test_grouped_by_customer_and_month(self):
        report = sales_report(self.company)
        customers = {row["customer_name"]: row for row in report["rows"]}
        self.assertEqual(customers["مؤسسة الدلتا"]["gross"], Decimal("1140.0000"))
        self.assertEqual(len(report["monthly"]), 2)

    def test_date_filter_narrows_the_period(self):
        report = sales_report(self.company, date_from=date(2026, 12, 1), date_to=date(2026, 12, 31))
        self.assertEqual(report["totals"]["count"], 1)
        self.assertEqual(report["totals"]["net"], Decimal("1000.0000"))

    def test_drafts_are_excluded(self):
        create_invoice(self.company, customer_name="عميل مسودة", posting_date=date(2026, 12, 21),
                       lines=[{"description": "بند", "quantity": "1", "unit_price": "9000"}])
        report = sales_report(self.company)
        self.assertEqual(report["totals"]["count"], 2)

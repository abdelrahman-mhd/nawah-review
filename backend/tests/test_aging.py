"""Aging buckets and the party statement."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.aging import aging, party_statement
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment

from .factories import make_company

TODAY = date(2026, 12, 31)


class AgingTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.old = create_invoice(self.company, customer_name="عميل قديم", posting_date=TODAY - timedelta(days=100),
                                  lines=[{"description": "أ", "quantity": "1", "unit_price": "1000"}])
        self.recent = create_invoice(self.company, customer_name="عميل جديد", posting_date=TODAY - timedelta(days=10),
                                     lines=[{"description": "ب", "quantity": "1", "unit_price": "500"}])
        post_invoice(self.old)
        post_invoice(self.recent)

    def test_balances_land_in_the_right_buckets(self):
        report = aging(self.company, as_of=TODAY)
        rows = {row["party"]: row for row in report["rows"]}
        self.assertEqual(rows["عميل قديم"]["buckets"][">90"], Decimal("1140.0000"))
        self.assertEqual(rows["عميل جديد"]["buckets"]["0-30"], Decimal("570.0000"))
        self.assertEqual(report["total"], Decimal("1710.0000"))

    def test_paid_invoices_leave_the_aging(self):
        post_payment(self.company, posting_date=TODAY, amount=Decimal("1140"), invoice=self.old)
        report = aging(self.company, as_of=TODAY)
        self.assertEqual(len(report["rows"]), 1)
        self.assertEqual(report["rows"][0]["party"], "عميل جديد")

    def test_party_statement_runs_a_balance(self):
        post_payment(self.company, posting_date=TODAY, amount=Decimal("400"), invoice=self.old)
        statement = party_statement(self.company, "عميل قديم")
        self.assertEqual(len(statement["entries"]), 2)
        self.assertEqual(statement["balance"], Decimal("740.0000"))
        self.assertEqual(statement["entries"][-1]["balance"], Decimal("740.0000"))

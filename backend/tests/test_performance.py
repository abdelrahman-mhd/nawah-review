"""Query budgets: reports must not run one query per invoice."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.aging import aging, party_statement
from apps.ledger.cashflow import cash_flow
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment
from apps.ledger.services import trial_balance

from .factories import make_company


class ReportQueryBudgetTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.invoices = []
        for index in range(25):
            invoice = create_invoice(
                self.company, customer_name=f"عميل {index % 5}",
                posting_date=date(2026, 1, 1) + timedelta(days=index * 3),
                lines=[{"description": "بند", "quantity": "1", "unit_price": "1000"}],
            )
            post_invoice(invoice)
            self.invoices.append(invoice)
        post_payment(self.company, kind="receipt", posting_date=date(2026, 2, 1),
                     amount=Decimal("1140"), party_name="عميل 0", invoice=self.invoices[0])

    def test_aging_is_one_query_regardless_of_invoice_count(self):
        with self.assertNumQueries(1):
            report = aging(self.company, as_of=date(2026, 12, 31))
        self.assertEqual(len(report["rows"]), 5)
        # 24 unpaid invoices of 1140 each (the first is settled by the receipt).
        self.assertEqual(report["total"], Decimal("27360.0000"))

    def test_party_statement_prefetches_allocations(self):
        with self.assertNumQueries(3):
            statement = party_statement(self.company, "عميل 0")
        self.assertEqual(statement["balance"], Decimal("4560.0000"))

    def test_trial_balance_and_cash_flow_stay_small(self):
        with self.assertNumQueries(2):
            trial_balance(self.company)
        with self.assertNumQueries(2):
            cash_flow(self.company)

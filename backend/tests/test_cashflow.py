"""Classified cash-flow statement: sections, ties to cash, opening balance."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.cashflow import cash_flow, classify
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment
from apps.ledger.services import GLLine, post_voucher

from .factories import make_company


class CashFlowTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = self.chart["110101"]
        self.capital = self.chart["3101"]
        self.furniture = self.chart["120101"]
        self.salary = self.chart["5102"]

        # 1 January: owner injects 10,000 cash (financing).
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="CF-1",
                     posting_date=date(2026, 1, 1),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("10000")),
                            GLLine(account_id=self.capital.id, credit=Decimal("10000"))])
        # 2 January: buys furniture for 3,000 cash (investing).
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="CF-2",
                     posting_date=date(2026, 1, 2),
                     lines=[GLLine(account_id=self.furniture.id, debit=Decimal("3000")),
                            GLLine(account_id=self.cash.id, credit=Decimal("3000"))])
        # 3 January: pays salaries 500 cash (operating).
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="CF-3",
                     posting_date=date(2026, 1, 3),
                     lines=[GLLine(account_id=self.salary.id, debit=Decimal("500")),
                            GLLine(account_id=self.cash.id, credit=Decimal("500"))])
        # 10 January: credit sale 1,000 + 14% VAT, collected on 15 January.
        invoice = create_invoice(self.company, customer_name="مؤسسة النور",
                                 posting_date=date(2026, 1, 10),
                                 lines=[{"description": "توريد", "quantity": "1", "unit_price": "1000"}])
        post_invoice(invoice)
        post_payment(self.company, kind="receipt", party_name="مؤسسة النور",
                     posting_date=date(2026, 1, 15), amount=Decimal("1140"), invoice=invoice)

    def test_sections_split_by_activity(self):
        report = cash_flow(self.company)
        self.assertEqual(report["financing"]["total"], Decimal("10000.0000"))
        self.assertEqual(report["investing"]["total"], Decimal("-3000.0000"))
        # -500 salaries, -1140 receivable, +1140 collection, +1000 revenue, +140 VAT
        self.assertEqual(report["operating"]["total"], Decimal("640.0000"))
        self.assertEqual(report["net_change"], Decimal("7640.0000"))

    def test_statement_ties_to_the_cash_accounts(self):
        report = cash_flow(self.company)
        self.assertTrue(report["balanced"])
        self.assertEqual(report["cash_change"], Decimal("7640.0000"))
        self.assertEqual(report["opening_cash"], Decimal("0"))
        self.assertEqual(report["closing_cash"], Decimal("7640.0000"))
        self.assertEqual(len(report["cash_rows"]), 2)  # cash box + bank
        self.assertEqual(sum(row["closing"] for row in report["cash_rows"]), Decimal("7640.0000"))

    def test_period_start_carries_an_opening_balance(self):
        report = cash_flow(self.company, date_from=date(2026, 1, 3), date_to=date(2026, 1, 31))
        self.assertEqual(report["opening_cash"], Decimal("7000.0000"))
        self.assertEqual(report["net_change"], Decimal("640.0000"))
        self.assertEqual(report["closing_cash"], Decimal("7640.0000"))
        self.assertTrue(report["balanced"])

    def test_classification_rules(self):
        self.assertEqual(classify(self.cash), "cash")
        self.assertEqual(classify(self.capital), "financing")
        self.assertEqual(classify(self.furniture), "investing")
        self.assertEqual(classify(self.chart["110301"]), "operating")
        self.assertEqual(classify(self.chart["210101"]), "operating")

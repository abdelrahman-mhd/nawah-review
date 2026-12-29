"""Period closing: P&L accounts zeroed into retained earnings."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AuditLog
from apps.ledger.models import JournalEntry, JournalLine
from apps.ledger.services import (
    GLLine,
    PostingError,
    close_period,
    post_journal,
    post_voucher,
    trial_balance,
)

from .factories import cash_account, expense_account, income_account, make_company

PERIOD_END = date(2026, 12, 31)


class PeriodClosingTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)
        self.expense = expense_account(chart)
        self.retained = chart["3102"]
        # revenue 1000 (cash), expense 400 (cash), so the period profit is 600
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="S-1",
                     posting_date=date(2026, 12, 10),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("1000")),
                            GLLine(account_id=self.income.id, credit=Decimal("1000"))])
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="S-2",
                     posting_date=date(2026, 12, 11),
                     lines=[GLLine(account_id=self.expense.id, debit=Decimal("400")),
                            GLLine(account_id=self.cash.id, credit=Decimal("400"))])

    def test_closing_zeroes_pl_and_moves_profit_to_retained_earnings(self):
        posting = close_period(self.company, PERIOD_END)
        self.assertEqual(posting.entries.count(), 3)
        self.assertTrue(
            AuditLog.objects.filter(company_id=self.company.id, action="period.closed").exists()
        )

        report = trial_balance(self.company)
        by_code = {row["account__code"]: row for row in report["rows"]}
        self.assertEqual(by_code[self.income.code]["closing"], Decimal("0.0000"))
        self.assertEqual(by_code[self.expense.code]["closing"], Decimal("0.0000"))
        self.assertEqual(by_code[self.retained.code]["closing"], Decimal("-600.0000"))
        self.assertTrue(report["balanced"])

    def test_cannot_close_the_same_period_twice(self):
        close_period(self.company, PERIOD_END)
        with self.assertRaises(PostingError) as ctx:
            close_period(self.company, PERIOD_END)
        self.assertEqual(ctx.exception.code, "PERIOD_ALREADY_CLOSED")

    def test_requires_a_closing_account(self):
        self.company.retained_earnings_account = None
        self.company.save(update_fields=["retained_earnings_account"])
        with self.assertRaises(PostingError) as ctx:
            close_period(self.company, PERIOD_END)
        self.assertEqual(ctx.exception.code, "NO_CLOSING_ACCOUNT")

    def test_nothing_to_close(self):
        empty_company, _ = make_company("شركة فاضية")
        with self.assertRaises(PostingError) as ctx:
            close_period(empty_company, PERIOD_END)
        self.assertEqual(ctx.exception.code, "NOTHING_TO_CLOSE")


class TrialBalanceMovementTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        cash, income = cash_account(chart), income_account(chart)
        self.cash_code = cash.code
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="M-1",
                     posting_date=date(2026, 11, 15),
                     lines=[GLLine(account_id=cash.id, debit=Decimal("500")),
                            GLLine(account_id=income.id, credit=Decimal("500"))])
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="M-2",
                     posting_date=date(2026, 12, 15),
                     lines=[GLLine(account_id=cash.id, debit=Decimal("300")),
                            GLLine(account_id=income.id, credit=Decimal("300"))])

    def test_opening_movement_and_closing(self):
        report = trial_balance(self.company, date_from=date(2026, 12, 1), date_to=date(2026, 12, 31))
        by_code = {row["account__code"]: row for row in report["rows"]}
        self.assertTrue(report["balanced"])
        # cash: opening 500 + movement 300 = closing 800
        self.assertEqual(by_code[self.cash_code]["opening"], Decimal("500.0000"))
        self.assertEqual(by_code[self.cash_code]["debit"], Decimal("300.0000"))
        self.assertEqual(by_code[self.cash_code]["closing"], Decimal("800.0000"))
        self.assertEqual(report["opening_total"], Decimal("0.0000"))

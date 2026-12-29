"""Foreign-currency revaluation restates open balances at a new rate."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.models import GLEntry
from apps.ledger.revaluation import open_foreign_balances, revalue_currency
from apps.ledger.services import GLLine, PostingError, post_voucher, trial_balance

from .factories import cash_account, income_account, make_company

POSTING_DATE = date(2026, 12, 20)
AS_OF = date(2026, 12, 31)


class RevaluationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)
        post_voucher(
            company=self.company, voucher_type="Journal Entry", voucher_id="FX-1",
            posting_date=POSTING_DATE,
            lines=[
                GLLine(account_id=self.cash.id, debit=Decimal("100"), txn_currency="USD",
                       txn_rate=Decimal("50")),
                GLLine(account_id=self.income.id, credit=Decimal("5000")),
            ],
        )

    def test_open_balance_is_reported_in_both_currencies(self):
        balances = open_foreign_balances(self.company, "USD")
        self.assertEqual(len(balances), 1)
        self.assertEqual(balances[0]["foreign"], Decimal("100.00"))
        self.assertEqual(balances[0]["base"], Decimal("5000.00"))

    def test_revaluation_posts_the_difference(self):
        posting, difference = revalue_currency(self.company, "USD", Decimal("52"), AS_OF)
        self.assertEqual(difference, Decimal("200.00"))
        self.assertEqual(posting.voucher_type, "Exchange Rate Revaluation")
        self.assertTrue(posting.voucher_id.startswith("FXR-2026-"))
        self.assertEqual(posting.entries.count(), 2)

        cash_line = posting.entries.get(remarks="إعادة تقييم USD")
        self.assertEqual(cash_line.debit, Decimal("200.0000"))
        self.assertTrue(trial_balance(self.company)["balanced"])

    def test_nothing_to_revalue_at_the_same_rate(self):
        with self.assertRaises(PostingError) as ctx:
            revalue_currency(self.company, "USD", Decimal("50"), AS_OF)
        self.assertEqual(ctx.exception.code, "NOTHING_TO_REVALUE")

    def test_invalid_rate_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            revalue_currency(self.company, "USD", Decimal("0"), AS_OF)
        self.assertEqual(ctx.exception.code, "INVALID_RATE")
        self.assertEqual(GLEntry.objects.filter(company=self.company).count(), 2)

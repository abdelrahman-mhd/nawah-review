"""Foreign-currency lines: rate required, base amount derived, base balance enforced."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.models import GLEntry
from apps.ledger.services import GLLine, PostingError, post_voucher, trial_balance

from .factories import cash_account, income_account, make_company

POSTING_DATE = date(2026, 12, 20)


class MultiCurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)

    def test_foreign_currency_line_is_converted_to_company_currency(self):
        posting = post_voucher(
            company=self.company, voucher_type="Journal Entry", voucher_id="FX-1",
            posting_date=POSTING_DATE,
            lines=[
                GLLine(account_id=self.cash.id, debit=Decimal("100"), txn_currency="USD",
                       txn_rate=Decimal("50")),
                GLLine(account_id=self.income.id, credit=Decimal("5000")),
            ],
        )
        usd_line = posting.entries.get(txn_currency="USD")
        self.assertEqual(usd_line.debit, Decimal("5000.0000"))
        self.assertEqual(usd_line.debit_fc, Decimal("100.0000"))
        self.assertEqual(usd_line.txn_rate, Decimal("50.00000000"))
        self.assertEqual(usd_line.currency_code, "EGP")

        report = trial_balance(self.company)
        self.assertTrue(report["balanced"])
        self.assertEqual(report["total_debit"], Decimal("5000.0000"))

    def test_missing_rate_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            post_voucher(
                company=self.company, voucher_type="Journal Entry", voucher_id="FX-2",
                posting_date=POSTING_DATE,
                lines=[
                    GLLine(account_id=self.cash.id, debit=Decimal("100"), txn_currency="USD"),
                    GLLine(account_id=self.income.id, credit=Decimal("100")),
                ],
            )
        self.assertEqual(ctx.exception.code, "MISSING_EXCHANGE_RATE")
        self.assertEqual(GLEntry.objects.count(), 0)

    def test_base_currency_still_has_to_balance(self):
        with self.assertRaises(PostingError) as ctx:
            post_voucher(
                company=self.company, voucher_type="Journal Entry", voucher_id="FX-3",
                posting_date=POSTING_DATE,
                lines=[
                    GLLine(account_id=self.cash.id, debit=Decimal("100"), txn_currency="USD",
                           txn_rate=Decimal("50")),
                    GLLine(account_id=self.income.id, credit=Decimal("4000")),
                ],
            )
        self.assertEqual(ctx.exception.code, "LEDGER_UNBALANCED")

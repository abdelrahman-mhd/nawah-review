"""Rules transferred from ERPNext (vendor/erpnext_gpl/account_rules.py)."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.services import GLLine, PostingError, post_voucher, reverse_posting

from .factories import cash_account, income_account, make_company

POSTING_DATE = date(2026, 12, 28)


class AccountRuleTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)

    def _post(self, debit_account, credit_account, amount="100"):
        return post_voucher(
            company=self.company, voucher_type="Journal Entry", voucher_id="RULE",
            posting_date=POSTING_DATE,
            lines=[GLLine(account_id=debit_account.id, debit=Decimal(amount)),
                   GLLine(account_id=credit_account.id, credit=Decimal(amount))],
        )

    def test_group_account_rejected(self):
        group = next(a for a in self.company.accounts.all() if a.is_group)
        with self.assertRaises(PostingError) as ctx:
            self._post(group, self.income)
        self.assertEqual(ctx.exception.code, "ACCOUNT_GROUP")

    def test_frozen_account_rejected(self):
        self.cash.is_frozen = True
        self.cash.save(update_fields=["is_frozen"])
        with self.assertRaises(PostingError) as ctx:
            self._post(self.cash, self.income)
        self.assertEqual(ctx.exception.code, "ACCOUNT_FROZEN")

    def test_balance_must_be_enforced(self):
        self.cash.balance_must_be = "credit"  # nonsense for a cash account on purpose
        self.cash.save(update_fields=["balance_must_be"])
        with self.assertRaises(PostingError) as ctx:
            self._post(self.cash, self.income)
        self.assertEqual(ctx.exception.code, "BALANCE_MUST_BE")

    def test_reversal_of_a_reversal_is_refused(self):
        posting = self._post(self.cash, self.income)
        reversal = reverse_posting(posting)
        with self.assertRaises(PostingError) as ctx:
            reverse_posting(reversal)
        self.assertEqual(ctx.exception.code, "ALREADY_REVERSED")

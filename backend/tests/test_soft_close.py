"""Soft period close: normal posting is blocked, supervised posting is audited."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AccountingPeriod, AuditLog
from apps.ledger.services import (
    GLLine, PostingError, post_voucher, reopen_period, soft_close_period,
)

from .factories import cash_account, expense_account, make_company, make_user


class SoftCloseTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = cash_account(self.chart)
        self.expense = expense_account(self.chart)
        self.period = AccountingPeriod.objects.create(
            company=self.company, name="ديسمبر ٢٠٢٦",
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 31),
        )
        self.accountant = make_user("accountant@example.com")

    def _post(self, voucher_id="SC-1", **kwargs):
        return post_voucher(
            company=self.company, voucher_type="Journal Entry", voucher_id=voucher_id,
            posting_date=date(2026, 12, 15),
            lines=[GLLine(account_id=self.expense.id, debit=Decimal("100")),
                   GLLine(account_id=self.cash.id, credit=Decimal("100"))],
            **kwargs,
        )

    def test_soft_close_blocks_normal_posting_and_is_audited(self):
        from apps.core.models import Membership

        Membership.objects.create(user=self.accountant, company=self.company, role="accountant")
        soft_close_period(self.company, self.period, actor=self.accountant)
        self.period.refresh_from_db()
        self.assertEqual(self.period.status, "soft_closed")
        self.assertTrue(AuditLog.objects.filter(company_id=self.company.id,
                                                action="period.soft_closed").exists())
        with self.assertRaises(PostingError) as caught:
            self._post(actor=self.accountant)
        self.assertEqual(caught.exception.code, "PERIOD_SOFT_CLOSED")

    def test_supervised_posting_is_allowed_after_soft_close(self):
        self._post(voucher_id="SC-0")
        soft_close_period(self.company, self.period)
        posting = self._post(voucher_id="SC-2", allow_soft_closed=True)
        self.assertEqual(posting.total_debit, Decimal("100.0000"))

    def test_reopen_restores_normal_posting(self):
        soft_close_period(self.company, self.period)
        reopen_period(self.company, self.period)
        self.period.refresh_from_db()
        self.assertEqual(self.period.status, "open")
        self._post(voucher_id="SC-3")

    def test_hard_closed_period_is_never_reopened(self):
        self.period.status = "hard_closed"
        self.period.save(update_fields=["status"])
        with self.assertRaises(PostingError) as caught:
            reopen_period(self.company, self.period)
        self.assertEqual(caught.exception.code, "PERIOD_CLOSED")

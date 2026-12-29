"""Reversal and account statement behaviour (Phase 0)."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AuditLog
from apps.ledger.models import GLEntry, JournalEntry, JournalLine, Posting
from apps.ledger.services import (
    PostingError,
    account_ledger,
    post_journal,
    reverse_journal,
    reverse_posting,
    trial_balance,
)

from .factories import cash_account, income_account, make_company

POSTING_DATE = date(2026, 12, 28)


class ReversalTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)
        self.journal = JournalEntry.objects.create(company=self.company, posting_date=POSTING_DATE,
                                                   notes="مبيعات نقدية")
        JournalLine.objects.create(journal=self.journal, line_no=1, account=self.cash, debit=Decimal("3000"))
        JournalLine.objects.create(journal=self.journal, line_no=2, account=self.income, credit=Decimal("3000"))
        self.posting = post_journal(self.journal)

    def test_reversal_zeroes_the_balance_and_keeps_the_original(self):
        reversal = reverse_journal(self.journal, reason="خطأ في المبلغ")
        self.posting.refresh_from_db()
        self.journal.refresh_from_db()

        self.assertEqual(self.posting.status, "reversed")
        self.assertEqual(self.posting.reversed_by_id, reversal.id)
        self.assertEqual(reversal.reversal_of_id, self.posting.id)
        self.assertEqual(reversal.total_debit, self.posting.total_debit)
        self.assertEqual(reversal.voucher_revision, self.posting.voucher_revision + 1)
        self.assertEqual(self.journal.status, "reversed")

        report = trial_balance(self.company)
        self.assertEqual(report["total_debit"], report["total_credit"])
        self.assertEqual(report["total_debit"], Decimal("6000.0000"))
        for row in report["rows"]:
            self.assertEqual(row["balance"], Decimal("0.0000"))

        self.assertEqual(self.posting.entries.count(), 2)
        self.assertEqual(GLEntry.objects.filter(posting=self.posting).count(), 2)
        self.assertTrue(
            AuditLog.objects.filter(company_id=self.company.id, action="posting.reversed").exists()
        )

    def test_cannot_reverse_twice(self):
        reverse_posting(self.posting)
        with self.assertRaises(PostingError) as ctx:
            reverse_posting(self.posting)
        self.assertEqual(ctx.exception.code, "ALREADY_REVERSED")
        self.assertEqual(Posting.objects.count(), 2)

    def test_cannot_reverse_a_draft_journal(self):
        draft = JournalEntry.objects.create(company=self.company, posting_date=POSTING_DATE)
        with self.assertRaises(PostingError) as ctx:
            reverse_journal(draft)
        self.assertEqual(ctx.exception.code, "NOT_POSTED")

    def test_account_statement_running_balance(self):
        statement = account_ledger(self.company, self.cash.id)
        self.assertEqual(statement["debit"], Decimal("3000.0000"))
        self.assertEqual(statement["closing"], Decimal("3000.0000"))

        reverse_posting(self.posting)
        statement = account_ledger(self.company, self.cash.id)
        self.assertEqual(len(statement["lines"]), 2)
        self.assertEqual(statement["closing"], Decimal("0.0000"))
        self.assertEqual(statement["lines"][-1]["balance"], Decimal("0.0000"))

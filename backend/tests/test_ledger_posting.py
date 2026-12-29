"""Ledger invariants: posting gateway + database triggers (V3.2 §4.4, §4.7).

Uses TransactionTestCase so deferred constraint triggers actually fire at COMMIT.
"""
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase

from apps.core.models import AccountingPeriod, AuditLog, OutboxEvent
from apps.ledger.models import GLEntry, JournalEntry, JournalLine, Posting
from apps.ledger.services import GLLine, PostingError, post_journal, post_voucher, trial_balance

from .factories import cash_account, expense_account, income_account, make_company

POSTING_DATE = date(2026, 12, 28)


class PostingGatewayTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = cash_account(self.chart)
        self.income = income_account(self.chart)
        self.expense = expense_account(self.chart)

    def test_balanced_posting_writes_gl_audit_and_outbox(self):
        posting = post_voucher(
            company=self.company,
            voucher_type="Journal Entry",
            voucher_id="T-1",
            posting_date=POSTING_DATE,
            lines=[
                GLLine(account_id=self.cash.id, debit=Decimal("1500.00")),
                GLLine(account_id=self.income.id, credit=Decimal("1500.00")),
            ],
        )
        self.assertEqual(posting.entries.count(), 2)
        self.assertEqual(posting.total_debit, Decimal("1500.0000"))
        self.assertEqual(AuditLog.objects.filter(company_id=self.company.id, action="posting.committed").count(), 1)
        self.assertEqual(OutboxEvent.objects.filter(company_id=self.company.id).count(), 1)

        report = trial_balance(self.company)
        self.assertTrue(report["balanced"])
        self.assertEqual(report["total_debit"], Decimal("1500.0000"))
        self.assertEqual(report["total_credit"], Decimal("1500.0000"))

    def test_unbalanced_rejected_before_write(self):
        with self.assertRaises(PostingError) as ctx:
            post_voucher(
                company=self.company,
                voucher_type="Journal Entry",
                voucher_id="T-2",
                posting_date=POSTING_DATE,
                lines=[
                    GLLine(account_id=self.cash.id, debit=Decimal("100")),
                    GLLine(account_id=self.income.id, credit=Decimal("90")),
                ],
            )
        self.assertEqual(ctx.exception.code, "LEDGER_UNBALANCED")
        self.assertEqual(Posting.objects.count(), 0)
        self.assertEqual(GLEntry.objects.count(), 0)

    def test_empty_posting_rejected(self):
        with self.assertRaises(PostingError) as ctx:
            post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="T-3",
                         posting_date=POSTING_DATE, lines=[])
        self.assertEqual(ctx.exception.code, "EMPTY_POSTING")

    def test_single_sided_line_rejected(self):
        with self.assertRaises(PostingError) as ctx:
            post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="T-4",
                         posting_date=POSTING_DATE,
                         lines=[GLLine(account_id=self.cash.id, debit=Decimal("50"))])
        self.assertEqual(ctx.exception.code, "LEDGER_UNBALANCED")

    def test_small_rounding_difference_goes_to_round_off_account(self):
        posting = post_voucher(
            company=self.company, voucher_type="Journal Entry", voucher_id="T-5",
            posting_date=POSTING_DATE,
            lines=[
                GLLine(account_id=self.cash.id, debit=Decimal("100.00")),
                GLLine(account_id=self.income.id, credit=Decimal("99.995")),
            ],
        )
        self.assertEqual(posting.entries.count(), 3)
        self.assertEqual(posting.total_debit, posting.total_credit)

    def test_hard_closed_period_blocks_posting(self):
        AccountingPeriod.objects.create(company=self.company, name="ديسمبر 2026",
                                        start_date=date(2026, 12, 1), end_date=date(2026, 12, 31),
                                        status="hard_closed")
        with self.assertRaises(PostingError) as ctx:
            post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="T-6",
                         posting_date=POSTING_DATE,
                         lines=[GLLine(account_id=self.cash.id, debit=Decimal("10")),
                                GLLine(account_id=self.income.id, credit=Decimal("10"))])
        self.assertEqual(ctx.exception.code, "PERIOD_CLOSED")

    def test_journal_entry_posts_and_gets_a_document_number(self):
        journal = JournalEntry.objects.create(company=self.company, posting_date=POSTING_DATE, notes="بيع نقدي")
        JournalLine.objects.create(journal=journal, line_no=1, account=self.cash, debit=Decimal("250"))
        JournalLine.objects.create(journal=journal, line_no=2, account=self.income, credit=Decimal("250"))
        posting = post_journal(journal)
        journal.refresh_from_db()
        self.assertEqual(journal.status, "posted")
        self.assertEqual(journal.posting_id, posting.id)
        self.assertTrue(journal.doc_number.startswith("JV-2026-"))

    def test_double_posting_rejected(self):
        journal = JournalEntry.objects.create(company=self.company, posting_date=POSTING_DATE)
        JournalLine.objects.create(journal=journal, line_no=1, account=self.cash, debit=Decimal("5"))
        JournalLine.objects.create(journal=journal, line_no=2, account=self.income, credit=Decimal("5"))
        post_journal(journal)
        with self.assertRaises(PostingError) as ctx:
            post_journal(journal)
        self.assertEqual(ctx.exception.code, "ALREADY_POSTED")


class DatabaseTriggerTests(TransactionTestCase):
    """These bypass the service layer on purpose: the database must refuse too."""

    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = cash_account(self.chart)
        self.income = income_account(self.chart)

    def test_unbalanced_gl_lines_are_refused_at_commit(self):
        with self.assertRaises(Exception) as ctx:
            with transaction.atomic():
                posting = Posting.objects.create(
                    company=self.company, voucher_type="Raw", voucher_id="R-1",
                    posting_date=POSTING_DATE, total_debit=Decimal("100"),
                    total_credit=Decimal("90"),
                )
                GLEntry.objects.create(posting=posting, company=self.company, line_no=1,
                                       posting_date=POSTING_DATE, account=self.cash,
                                       debit=Decimal("100"))
                GLEntry.objects.create(posting=posting, company=self.company, line_no=2,
                                       posting_date=POSTING_DATE, account=self.income,
                                       credit=Decimal("90"))
        self.assertIn("LEDGER_UNBALANCED", str(ctx.exception))
        self.assertEqual(Posting.objects.count(), 0)

    def test_posting_without_lines_is_refused_at_commit(self):
        with self.assertRaises(Exception) as ctx:
            with transaction.atomic():
                Posting.objects.create(company=self.company, voucher_type="Raw", voucher_id="R-2",
                                       posting_date=POSTING_DATE, total_debit=0, total_credit=0)
        self.assertIn("LEDGER_UNBALANCED", str(ctx.exception))

    def test_gl_rows_cannot_be_updated(self):
        posting = post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="R-3",
                               posting_date=POSTING_DATE,
                               lines=[GLLine(account_id=self.cash.id, debit=Decimal("10")),
                                      GLLine(account_id=self.income.id, credit=Decimal("10"))])
        entry = posting.entries.first()
        with self.assertRaises(Exception) as ctx:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("UPDATE ledger_glentry SET debit = 999 WHERE id = %s", [entry.id])
        self.assertIn("LEDGER_APPEND_ONLY", str(ctx.exception))
        entry.refresh_from_db()
        self.assertEqual(entry.debit, Decimal("10.0000"))

    def test_gl_rows_cannot_be_deleted(self):
        posting = post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="R-4",
                               posting_date=POSTING_DATE,
                               lines=[GLLine(account_id=self.cash.id, debit=Decimal("10")),
                                      GLLine(account_id=self.income.id, credit=Decimal("10"))])
        with self.assertRaises(Exception) as ctx:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("DELETE FROM ledger_glentry WHERE posting_id = %s", [posting.id])
        self.assertIn("LEDGER_APPEND_ONLY", str(ctx.exception))

    def test_audit_rows_cannot_be_updated_or_deleted(self):
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="R-5",
                     posting_date=POSTING_DATE,
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("10")),
                            GLLine(account_id=self.income.id, credit=Decimal("10"))])
        audit_id = AuditLog.objects.first().id
        with self.assertRaises(Exception):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("UPDATE core_auditlog SET action = 'tampered' WHERE id = %s", [audit_id])
        with self.assertRaises(Exception):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("DELETE FROM core_auditlog WHERE id = %s", [audit_id])

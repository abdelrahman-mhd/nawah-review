"""The SECURITY DEFINER gateway is the only way postings get written."""
import json

from django.db import connection, transaction
from django.test import TransactionTestCase

from apps.ledger.models import GLEntry, Posting
from apps.ledger.services import GLLine, post_voucher

from .factories import cash_account, income_account, make_company
from datetime import date


class PostingFunctionTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)

    def _call(self, lines):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT nawah_append_posting(%s, %s, %s, %s, %s, %s, %s::jsonb, %s)",
                [self.company.id, "Raw", "R-1", 1, date(2026, 12, 20), "EGP",
                 json.dumps(lines), None],
            )
            return cursor.fetchone()[0]

    def test_function_refuses_unbalanced_lines(self):
        with self.assertRaises(Exception) as ctx:
            with transaction.atomic():
                self._call([
                    {"account_id": self.cash.id, "debit": "100", "credit": "0"},
                    {"account_id": self.income.id, "debit": "0", "credit": "90"},
                ])
        self.assertIn("LEDGER_UNBALANCED", str(ctx.exception))
        self.assertEqual(Posting.objects.count(), 0)

    def test_function_refuses_a_single_line(self):
        with self.assertRaises(Exception) as ctx:
            with transaction.atomic():
                self._call([{"account_id": self.cash.id, "debit": "100", "credit": "0"}])
        self.assertIn("LEDGER_UNBALANCED", str(ctx.exception))

    def test_balanced_lines_are_written(self):
        with transaction.atomic():
            posting_id = self._call([
                {"account_id": self.cash.id, "debit": "100", "credit": "0"},
                {"account_id": self.income.id, "debit": "0", "credit": "100"},
            ])
        posting = Posting.objects.get(pk=posting_id)
        self.assertEqual(posting.entries.count(), 2)
        self.assertEqual(posting.total_debit, posting.total_credit)

    def test_python_gateway_goes_through_the_function(self):
        posting = post_voucher(
            company=self.company, voucher_type="Journal Entry", voucher_id="T-1",
            posting_date=date(2026, 12, 20),
            lines=[GLLine(account_id=self.cash.id, debit=100),
                   GLLine(account_id=self.income.id, credit=100)],
        )
        self.assertEqual(GLEntry.objects.filter(posting=posting).count(), 2)

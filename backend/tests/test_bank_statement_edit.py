"""كشف البنك: تعديل بيانات الكشف وحذفه بأمان."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.ledger.bank_actions import BankError, delete_statement, edit_statement
from apps.ledger.models import BankStatement
from apps.ledger.reconciliation import auto_match, create_statement
from apps.ledger.services import GLLine, post_voucher

from .factories import make_company, make_user


class BankStatementEditTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.bank = self.chart["110201"]
        self.capital = self.chart["3101"]
        self.owner = make_user("bank-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="BK-1",
                     posting_date=date(2026, 1, 5),
                     lines=[GLLine(account_id=self.bank.id, debit=Decimal("5000")),
                            GLLine(account_id=self.capital.id, credit=Decimal("5000"))])
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.statement = create_statement(
            self.company, self.bank, date(2026, 1, 1), date(2026, 1, 31),
            opening_balance=Decimal("1000"), closing_balance=Decimal("6000"),
            name="كشف يناير",
            lines=[{"date": date(2026, 1, 6), "description": "إيداع", "amount": "5000"}],
        )

    # ---------- التعديل ----------

    def test_the_edit_screen_opens_with_the_current_values(self):
        page = self.client.get(reverse("bank_statement_edit", args=[self.statement.id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "كشف يناير")
        self.assertContains(page, "01/01/2026")

    def test_editing_the_period_and_balances_is_saved(self):
        self.client.post(reverse("bank_statement_edit", args=[self.statement.id]), {
            "name": "كشف يناير (معدّل)",
            "period_start_text": "02/01/2026",
            "period_end_text": "30/01/2026",
            "opening_balance": "1,200.50",
            "closing_balance": "5800",
        })
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.name, "كشف يناير (معدّل)")
        self.assertEqual(self.statement.period_start, date(2026, 1, 2))
        self.assertEqual(self.statement.period_end, date(2026, 1, 30))
        self.assertEqual(self.statement.opening_balance, Decimal("1200.5000"))
        self.assertEqual(self.statement.closing_balance, Decimal("5800.0000"))

    def test_a_period_that_ends_before_it_starts_is_refused(self):
        response = self.client.post(reverse("bank_statement_edit", args=[self.statement.id]), {
            "name": "غلط", "period_start_text": "20/01/2026", "period_end_text": "01/01/2026",
            "opening_balance": "0", "closing_balance": "0",
        })
        self.assertEqual(response.status_code, 200)
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.name, "كشف يناير")
        self.assertEqual(self.statement.period_start, date(2026, 1, 1))

    def test_editing_keeps_the_lines(self):
        edit_statement(self.statement, {"name": "تعديل", "period_start_text": "01/01/2026",
                                        "period_end_text": "31/01/2026",
                                        "opening_balance": "0", "closing_balance": "0"},
                       actor=self.owner)
        self.assertEqual(self.statement.lines.count(), 1)

    # ---------- الحذف ----------

    def test_deleting_a_statement_without_matches_removes_it_and_its_lines(self):
        self.client.post(reverse("bank_statement_delete", args=[self.statement.id]))
        self.assertFalse(BankStatement.objects.filter(pk=self.statement.pk).exists())

    def test_a_statement_with_a_matched_line_cannot_be_deleted(self):
        auto_match(self.statement)
        self.assertEqual(self.statement.lines.filter(matched_entry__isnull=False).count(), 1)
        response = self.client.post(reverse("bank_statement_delete", args=[self.statement.id]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(BankStatement.objects.filter(pk=self.statement.pk).exists())
        with self.assertRaises(BankError):
            delete_statement(self.statement, actor=self.owner)

    def test_the_list_offers_edit_and_delete_for_each_statement(self):
        page = self.client.get(reverse("bank_statement_list"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("bank_statement_edit", args=[self.statement.id]))
        self.assertContains(page, reverse("bank_statement_delete", args=[self.statement.id]))

"""Bank reconciliation: auto-matching, book/bank items, and the difference."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.payments import post_payment
from apps.ledger.reconciliation import auto_match, create_statement, reconciliation
from apps.ledger.services import GLLine, post_voucher

from .factories import make_company


class ReconciliationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.bank = self.chart["110201"]
        self.cash = self.chart["110101"]
        self.capital = self.chart["3101"]

        # Two book movements on the bank account in January.
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="BR-1",
                     posting_date=date(2026, 1, 5),
                     lines=[GLLine(account_id=self.bank.id, debit=Decimal("5000")),
                            GLLine(account_id=self.capital.id, credit=Decimal("5000"))])
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="BR-2",
                     posting_date=date(2026, 1, 12),
                     lines=[GLLine(account_id=self.chart["5103"].id, debit=Decimal("1200")),
                            GLLine(account_id=self.bank.id, credit=Decimal("1200"))])

    def test_auto_match_pairs_lines_by_amount_and_date(self):
        statement = create_statement(
            self.company, self.bank, date(2026, 1, 1), date(2026, 1, 31),
            opening_balance=Decimal("0"), closing_balance=Decimal("3800"),
            lines=[
                {"date": date(2026, 1, 6), "description": "إيداع", "amount": "5000"},
                {"date": date(2026, 1, 13), "description": "إيجار", "amount": "-1200"},
            ],
        )
        self.assertEqual(auto_match(statement), 2)
        report = reconciliation(statement)
        self.assertEqual(report["matched_count"], 2)
        self.assertEqual(report["book_items"], [])
        self.assertEqual(report["bank_items"], [])
        self.assertEqual(report["book_balance"], Decimal("3800.0000"))
        self.assertTrue(report["balanced"])

    def test_unmatched_book_item_explains_the_difference(self):
        statement = create_statement(
            self.company, self.bank, date(2026, 1, 1), date(2026, 1, 31),
            opening_balance=Decimal("0"), closing_balance=Decimal("5000"),
            lines=[{"date": date(2026, 1, 6), "description": "إيداع", "amount": "5000"}],
        )
        auto_match(statement)
        report = reconciliation(statement)
        # The rent cheque is in the books but has not cleared the bank yet.
        self.assertEqual(len(report["book_items"]), 1)
        self.assertEqual(report["book_total"], Decimal("-1200.0000"))
        self.assertEqual(report["difference"], Decimal("-1200.0000"))
        self.assertTrue(report["balanced"])

    def test_bank_charge_on_the_statement_only(self):
        statement = create_statement(
            self.company, self.bank, date(2026, 1, 1), date(2026, 1, 31),
            opening_balance=Decimal("0"), closing_balance=Decimal("3745"),
            lines=[
                {"date": date(2026, 1, 6), "description": "إيداع", "amount": "5000"},
                {"date": date(2026, 1, 13), "description": "إيجار", "amount": "-1200"},
                {"date": date(2026, 1, 31), "description": "مصاريف بنكية", "amount": "-55"},
            ],
        )
        self.assertEqual(auto_match(statement), 2)
        report = reconciliation(statement)
        self.assertEqual(len(report["bank_items"]), 1)
        self.assertEqual(report["bank_total"], Decimal("-55.0000"))
        self.assertTrue(report["balanced"])
        self.assertTrue(report["closing_matches"])

    def test_a_statement_line_never_matches_a_cash_box_entry(self):
        post_payment(self.company, posting_date=date(2026, 1, 20), amount=Decimal("700"),
                     kind="payment", party_name="مورد", cash_account=self.cash)
        statement = create_statement(
            self.company, self.bank, date(2026, 1, 1), date(2026, 1, 31),
            opening_balance=Decimal("0"), closing_balance=Decimal("-700"),
            lines=[{"date": date(2026, 1, 20), "description": "سحب", "amount": "-700"}],
        )
        self.assertEqual(auto_match(statement), 0)
        self.assertEqual(len(reconciliation(statement)["bank_items"]), 1)


class BankStatementScreenTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        from apps.core.models import Membership

        from .factories import make_user

        self.company, self.chart = make_company()
        self.bank = self.chart["110201"]
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="UI-1",
                     posting_date=date(2026, 1, 5),
                     lines=[GLLine(account_id=self.bank.id, debit=Decimal("5000")),
                            GLLine(account_id=self.chart["3101"].id, credit=Decimal("5000"))])
        self.user = make_user("bank@example.com")
        Membership.objects.create(user=self.user, company=self.company, role="accountant")
        self.client = Client()
        self.client.force_login(self.user)

    def test_statement_is_created_matched_and_rendered(self):
        response = self.client.post("/bank/new/", {
            "bank_account": self.bank.id, "name": "كشف يناير",
            "period_start": "01/01/2026", "period_end": "31/01/2026",
            "opening_balance": "0", "closing_balance": "5000",
            "lines": "06/01/2026 | إيداع | 5000\n31/01/2026 | مصاريف بنكية | -55",
        })
        self.assertEqual(response.status_code, 302)
        detail = self.client.get(response.url)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "كشف يناير")
        self.assertContains(detail, "1/2")  # one of two lines matched
        listing = self.client.get("/bank/")
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "التسوية البنكية")

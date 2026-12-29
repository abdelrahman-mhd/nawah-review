"""Role permissions enforced in the service layer (V3.2 §6.1)."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AuditLog, Membership
from apps.core.permissions import PermissionDenied, permissions_for, require_permission
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.services import PostingError, post_journal
from apps.ledger.models import JournalEntry, JournalLine

from .factories import cash_account, income_account, make_company, make_user

POSTING_DATE = date(2026, 12, 20)


class RolePermissionTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)
        self.accountant = make_user("accountant@example.com")
        self.auditor = make_user("auditor@example.com")
        self.sales = make_user("sales@example.com")
        Membership.objects.create(user=self.accountant, company=self.company, role="accountant")
        Membership.objects.create(user=self.auditor, company=self.company, role="auditor")
        Membership.objects.create(user=self.sales, company=self.company, role="sales")

    def _journal(self):
        journal = JournalEntry.objects.create(company=self.company, posting_date=POSTING_DATE)
        JournalLine.objects.create(journal=journal, line_no=1, account=self.cash, debit=Decimal("100"))
        JournalLine.objects.create(journal=journal, line_no=2, account=self.income, credit=Decimal("100"))
        return journal

    def test_owner_wildcard_and_auditor_read_only(self):
        owner_membership = Membership.objects.create(
            user=make_user("owner2@example.com"), company=self.company, role="owner"
        )
        self.assertIn("journal.post", permissions_for(owner_membership))
        auditor_membership = Membership.objects.get(user=self.auditor)
        self.assertIn("report.view", permissions_for(auditor_membership))
        self.assertNotIn("journal.post", permissions_for(auditor_membership))

    def test_auditor_cannot_post_a_journal(self):
        with self.assertRaises(PermissionDenied):
            post_journal(self._journal(), actor=self.auditor)
        self.assertTrue(
            AuditLog.objects.filter(company_id=self.company.id, action="permission.denied").exists()
        )

    def test_sales_can_create_but_not_post_an_invoice(self):
        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=POSTING_DATE,
            lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}], actor=self.sales,
        )
        with self.assertRaises(PermissionDenied):
            post_invoice(invoice, actor=self.sales)

    def test_accountant_can_post(self):
        posting = post_journal(self._journal(), actor=self.accountant)
        self.assertEqual(posting.entries.count(), 2)

    def test_non_member_is_refused(self):
        stranger = make_user("stranger2@example.com")
        with self.assertRaises(PermissionDenied):
            require_permission(stranger, self.company, "journal.post")

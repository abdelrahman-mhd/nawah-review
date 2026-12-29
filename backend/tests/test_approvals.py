"""Approval thresholds and separation of duties."""
from datetime import date

from django.test import TransactionTestCase

from apps.core.approvals import ApprovalRequired, approve, request_approval
from apps.core.models import ApprovalPolicy, Membership
from apps.ledger.invoicing import create_invoice, post_invoice

from .factories import make_company, make_user

POSTING_DATE = date(2026, 12, 20)


class ApprovalTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.sales = make_user("sales3@example.com")
        self.accountant = make_user("acc3@example.com")
        self.owner = make_user("owner3@example.com")
        Membership.objects.create(user=self.sales, company=self.company, role="sales")
        Membership.objects.create(user=self.accountant, company=self.company, role="accountant")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        ApprovalPolicy.objects.create(company=self.company, document_type="Invoice", operation="post",
                                      threshold="5000", approver_role="owner")

    def _invoice(self, amount="6000"):
        return create_invoice(
            self.company, customer_name="عميل كبير", posting_date=POSTING_DATE,
            lines=[{"description": "توريد", "quantity": "1", "unit_price": amount}],
            actor=self.sales,
        )

    def test_invoice_above_threshold_needs_approval(self):
        invoice = self._invoice()
        with self.assertRaises(ApprovalRequired):
            post_invoice(invoice, actor=self.accountant)

    def test_approved_request_unblocks_the_posting(self):
        invoice = self._invoice()
        request = request_approval(self.company, document_type="Invoice", operation="post",
                                   document_id=str(invoice.id), amount=invoice.grand_total,
                                   requester=self.sales, reason="عميل جديد")
        approve(request, self.owner, "موافق")
        posting = post_invoice(invoice, actor=self.accountant)
        self.assertEqual(posting.entries.count(), 3)

    def test_requester_cannot_approve_their_own_request(self):
        invoice = self._invoice()
        request = request_approval(self.company, document_type="Invoice", operation="post",
                                   document_id=str(invoice.id), amount=invoice.grand_total,
                                   requester=self.sales)
        with self.assertRaises(ApprovalRequired):
            approve(request, self.sales)

    def test_below_threshold_posts_without_approval(self):
        invoice = create_invoice(
            self.company, customer_name="عميل صغير", posting_date=POSTING_DATE,
            lines=[{"description": "بند", "quantity": "1", "unit_price": "1000"}], actor=self.sales,
        )
        posting = post_invoice(invoice, actor=self.accountant)
        self.assertEqual(posting.entries.count(), 3)

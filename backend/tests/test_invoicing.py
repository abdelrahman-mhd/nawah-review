"""Sales invoice: totals, numbering, posting and the ledger it produces."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Invoice
from apps.ledger.services import PostingError, trial_balance

from .factories import make_company

POSTING_DATE = date(2026, 12, 20)


class InvoiceTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()

    def _draft(self, lines=None):
        return create_invoice(
            self.company, customer_name="شركة الوفاء", posting_date=POSTING_DATE,
            lines=lines or [
                {"description": "خدمات استشارية", "quantity": "2", "unit_price": "500"},
            ],
        )

    def test_totals_are_computed_with_vat(self):
        invoice = self._draft()
        self.assertEqual(invoice.net_total, Decimal("1000.0000"))
        self.assertEqual(invoice.vat_total, Decimal("140.0000"))
        self.assertEqual(invoice.grand_total, Decimal("1140.0000"))
        self.assertEqual(invoice.status, "draft")

    def test_posting_numbers_the_invoice_and_writes_the_ledger(self):
        invoice = self._draft()
        posting = post_invoice(invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(invoice.doc_number, "INV-2026-000001")
        self.assertEqual(posting.entries.count(), 3)
        self.assertTrue(trial_balance(self.company)["balanced"])

    def test_second_invoice_gets_the_next_number(self):
        post_invoice(self._draft())
        second_invoice = self._draft()
        post_invoice(second_invoice)
        second_invoice.refresh_from_db()
        self.assertEqual(second_invoice.doc_number, "INV-2026-000002")

    def test_cannot_post_twice(self):
        invoice = self._draft()
        post_invoice(invoice)
        with self.assertRaises(PostingError) as ctx:
            post_invoice(invoice)
        self.assertEqual(ctx.exception.code, "ALREADY_POSTED")

    def test_empty_invoice_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            create_invoice(self.company, customer_name="بدون سطور", posting_date=POSTING_DATE, lines=[])
        self.assertEqual(ctx.exception.code, "EMPTY_INVOICE")
        self.assertEqual(Invoice.objects.count(), 0)


class PurchaseInvoiceTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()

    def test_purchase_posts_expense_vat_and_payable(self):
        invoice = create_invoice(
            self.company, customer_name="مورد الأمل", posting_date=POSTING_DATE,
            lines=[{"description": "مواد خام", "quantity": "10", "unit_price": "100"}],
            kind="purchase",
        )
        self.assertEqual(invoice.grand_total, Decimal("1140.0000"))
        posting = post_invoice(invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.doc_number, "PINV-2026-000001")
        self.assertEqual(posting.voucher_type, "Purchase Invoice")
        self.assertEqual(posting.entries.count(), 3)
        self.assertTrue(trial_balance(self.company)["balanced"])

        payable = posting.entries.get(remarks="موردون")
        vat_line = posting.entries.get(remarks="ضريبة مشتريات")
        self.assertEqual(payable.credit, Decimal("1140.0000"))
        self.assertEqual(vat_line.debit, Decimal("140.0000"))

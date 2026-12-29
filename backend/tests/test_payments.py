"""Receipts and payments: settle an invoice and clear the party balance."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import PAYMENT, RECEIPT, post_payment
from apps.ledger.services import PostingError, trial_balance

from .factories import make_company

POSTING_DATE = date(2026, 12, 20)


class PaymentTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.invoice = create_invoice(
            self.company, customer_name="مؤسسة الدلتا", posting_date=POSTING_DATE,
            lines=[{"description": "توريد", "quantity": "1", "unit_price": "1000"}],
        )
        post_invoice(self.invoice)

    def test_receipt_settles_the_invoice(self):
        payment = post_payment(
            self.company, posting_date=POSTING_DATE, amount=Decimal("1140"),
            kind=RECEIPT, party_name="مؤسسة الدلتا", invoice=self.invoice,
        )
        self.invoice.refresh_from_db()
        self.assertEqual(payment.doc_number, "REC-2026-000001")
        self.assertEqual(payment.posting.entries.count(), 2)
        self.assertEqual(self.invoice.status, "paid")

        report = trial_balance(self.company)
        by_code = {row["account__code"]: row for row in report["rows"]}
        receivable = [row for code, row in by_code.items() if row["account__root_type"] == "asset"
                      and row["closing"] == Decimal("0.0000")]
        self.assertTrue(receivable)
        self.assertTrue(report["balanced"])

    def test_partial_receipt_keeps_the_invoice_open(self):
        post_payment(self.company, posting_date=POSTING_DATE, amount=Decimal("500"),
                     kind=RECEIPT, invoice=self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "posted")

    def test_payment_to_supplier_credits_cash(self):
        purchase = create_invoice(
            self.company, customer_name="مورد الأمل", posting_date=POSTING_DATE,
            lines=[{"description": "مواد", "quantity": "1", "unit_price": "200"}],
            kind="purchase",
        )
        post_invoice(purchase)
        payment = post_payment(self.company, posting_date=POSTING_DATE, amount=Decimal("228"),
                               kind=PAYMENT, party_name="مورد الأمل", invoice=purchase)
        self.assertTrue(payment.doc_number.startswith("PAY-2026-"))
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, "paid")

    def test_zero_amount_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            post_payment(self.company, posting_date=POSTING_DATE, amount=Decimal("0"))
        self.assertEqual(ctx.exception.code, "INVALID_AMOUNT")

"""Full return of an invoice: mirror posting, invoice marked returned."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.returns import return_invoice
from apps.ledger.services import PostingError, trial_balance

from .factories import make_company

SALE_DATE = date(2026, 12, 20)
RETURN_DATE = date(2026, 12, 27)


class ReturnTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.invoice = create_invoice(
            self.company, customer_name="مؤسسة الدلتا", posting_date=SALE_DATE,
            lines=[{"description": "توريد", "quantity": "1", "unit_price": "1000"}],
        )
        post_invoice(self.invoice)

    def test_return_reverses_the_invoice_on_the_return_date(self):
        posting = return_invoice(self.invoice, posting_date=RETURN_DATE, reason="بضاعة معيبة")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "returned")
        self.assertEqual(posting.posting_date, RETURN_DATE)
        self.assertEqual(posting.reversal_of_id, self.invoice.posting_id)
        self.assertEqual(posting.entries.count(), 3)

        report = trial_balance(self.company)
        self.assertTrue(report["balanced"])
        for row in report["rows"]:
            self.assertEqual(row["closing"], Decimal("0.0000"))

    def test_cannot_return_a_draft(self):
        draft = create_invoice(self.company, customer_name="عميل", posting_date=SALE_DATE,
                               lines=[{"description": "بند", "quantity": "1", "unit_price": "10"}])
        with self.assertRaises(PostingError) as ctx:
            return_invoice(draft)
        self.assertEqual(ctx.exception.code, "NOT_POSTED")

    def test_cannot_return_twice(self):
        return_invoice(self.invoice, posting_date=RETURN_DATE)
        with self.assertRaises(PostingError) as ctx:
            return_invoice(self.invoice, posting_date=RETURN_DATE)
        self.assertEqual(ctx.exception.code, "ALREADY_RETURNED")


class PartialReturnTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.invoice = create_invoice(
            self.company, customer_name="مؤسسة الدلتا", posting_date=SALE_DATE,
            lines=[{"description": "توريد", "quantity": "1", "unit_price": "1000"}],
        )
        post_invoice(self.invoice)

    def test_partial_return_credits_only_the_returned_share(self):
        posting = return_invoice(self.invoice, amount=Decimal("570"), posting_date=RETURN_DATE,
                                 reason="إرجاع نصف الكمية")
        self.invoice.refresh_from_db()
        self.assertEqual(posting.voucher_type, "Credit Note")
        self.assertEqual(self.invoice.status, "partially_returned")
        self.assertEqual(self.invoice.returned_total, Decimal("570.0000"))
        self.assertEqual(self.invoice.returned_net, Decimal("500.0000"))
        self.assertEqual(self.invoice.returned_vat, Decimal("70.0000"))
        self.assertEqual(posting.entries.count(), 3)
        self.assertTrue(trial_balance(self.company)["balanced"])

    def test_two_partial_returns_complete_the_invoice(self):
        return_invoice(self.invoice, amount=Decimal("570"), posting_date=RETURN_DATE)
        return_invoice(self.invoice, amount=Decimal("570"), posting_date=RETURN_DATE)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "returned")
        self.assertEqual(self.invoice.returned_total, self.invoice.grand_total)

    def test_return_cannot_exceed_the_remaining_amount(self):
        return_invoice(self.invoice, amount=Decimal("570"), posting_date=RETURN_DATE)
        with self.assertRaises(PostingError) as ctx:
            return_invoice(self.invoice, amount=Decimal("800"), posting_date=RETURN_DATE)
        self.assertEqual(ctx.exception.code, "RETURN_EXCEEDS_REMAINING")

    def test_zero_return_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            return_invoice(self.invoice, amount=Decimal("0"), posting_date=RETURN_DATE)
        self.assertEqual(ctx.exception.code, "INVALID_AMOUNT")

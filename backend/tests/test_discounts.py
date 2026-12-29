"""Line and invoice discounts, applied before VAT."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice
from apps.ledger.services import PostingError

from .factories import make_company

POSTING_DATE = date(2026, 12, 20)


class DiscountTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()

    def _invoice(self, lines, **kwargs):
        return create_invoice(self.company, customer_name="عميل", posting_date=POSTING_DATE,
                              lines=lines, **kwargs)

    def test_line_discount_reduces_net_before_vat(self):
        invoice = self._invoice([{"description": "بند", "quantity": "2", "unit_price": "500",
                                  "discount_percent": "10"}])
        self.assertEqual(invoice.net_total, Decimal("900.0000"))
        self.assertEqual(invoice.discount_total, Decimal("100.0000"))
        self.assertEqual(invoice.vat_total, Decimal("126.0000"))
        self.assertEqual(invoice.grand_total, Decimal("1026.0000"))

    def test_invoice_percent_discount_applies_after_line_discounts(self):
        invoice = self._invoice(
            [{"description": "بند", "quantity": "1", "unit_price": "1000", "discount_percent": "10"}],
            discount_type="percent", discount_value="10",
        )
        self.assertEqual(invoice.net_total, Decimal("810.0000"))
        self.assertEqual(invoice.discount_total, Decimal("190.0000"))
        self.assertEqual(invoice.grand_total, Decimal("923.4000"))

    def test_invoice_amount_discount(self):
        invoice = self._invoice([{"description": "بند", "quantity": "1", "unit_price": "1000"}],
                                discount_type="amount", discount_value="150")
        self.assertEqual(invoice.net_total, Decimal("850.0000"))
        self.assertEqual(invoice.vat_total, Decimal("119.0000"))

    def test_discount_larger_than_the_lines_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            self._invoice([{"description": "بند", "quantity": "1", "unit_price": "100"}],
                          discount_type="amount", discount_value="150")
        self.assertEqual(ctx.exception.code, "INVALID_DISCOUNT")

    def test_percent_over_hundred_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            self._invoice([{"description": "بند", "quantity": "1", "unit_price": "100",
                            "discount_percent": "120"}])
        self.assertEqual(ctx.exception.code, "INVALID_DISCOUNT")

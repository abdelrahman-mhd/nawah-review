"""Scenarios 15 and 16: one receipt across invoices, and unallocated excess."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.allocation import AllocationError, invoice_remaining
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment

from .factories import make_company

D = date(2026, 12, 20)


class AllocationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.first = create_invoice(self.company, customer_name="عميل", posting_date=D,
                                    lines=[{"description": "أ", "quantity": "1", "unit_price": "1000"}])
        self.second = create_invoice(self.company, customer_name="عميل", posting_date=D,
                                     lines=[{"description": "ب", "quantity": "1", "unit_price": "500"}])
        post_invoice(self.first)
        post_invoice(self.second)

    def test_scenario_15_one_receipt_across_two_invoices(self):
        payment = post_payment(
            self.company, posting_date=D, amount=Decimal("1200"), party_name="عميل",
            allocations=[(self.first, Decimal("1000")), (self.second, Decimal("200"))],
        )
        self.assertEqual(payment.allocations.count(), 2)
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual(self.first.status, "posted")  # 1140 total, only 1000 allocated
        self.assertEqual(invoice_remaining(self.second), Decimal("370.0000"))

    def test_allocation_cannot_exceed_the_receipt(self):
        with self.assertRaises(AllocationError):
            post_payment(self.company, posting_date=D, amount=Decimal("100"),
                         allocations=[(self.first, Decimal("500"))])

    def test_scenario_16_unallocated_excess_stays_as_an_advance(self):
        payment = post_payment(self.company, posting_date=D, amount=Decimal("2000"),
                               party_name="عميل", invoice=self.first)
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, "paid")
        self.assertEqual(invoice_remaining(self.first), Decimal("0.0000"))
        allocated = sum(a.amount for a in payment.allocations.all())
        self.assertEqual(allocated, Decimal("1140.0000"))
        self.assertEqual(Decimal(payment.amount) - allocated, Decimal("860.0000"))

    def test_allocation_above_the_invoice_remaining_is_refused(self):
        post_payment(self.company, posting_date=D, amount=Decimal("1000"),
                     allocations=[(self.first, Decimal("1000"))])
        with self.assertRaises(AllocationError):
            post_payment(self.company, posting_date=D, amount=Decimal("500"),
                         allocations=[(self.first, Decimal("500"))])

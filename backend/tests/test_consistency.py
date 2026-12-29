"""Consistency invariants catch drift instead of hiding it."""
from datetime import date
from decimal import Decimal

from django.core.management import call_command
from django.test import TransactionTestCase

from apps.ledger.consistency import check_company
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Invoice
from apps.ledger.payments import post_payment

from .factories import make_company

D = date(2026, 12, 20)


class ConsistencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.invoice = create_invoice(self.company, customer_name="عميل", posting_date=D,
                                      lines=[{"description": "أ", "quantity": "1", "unit_price": "1000"}])
        post_invoice(self.invoice)
        post_payment(self.company, posting_date=D, amount=Decimal("400"), invoice=self.invoice)

    def test_clean_books_pass_every_check(self):
        results = check_company(self.company)
        self.assertTrue(all(result["ok"] for result in results), results)

    def test_drift_in_an_invoice_total_is_reported(self):
        Invoice.objects.filter(pk=self.invoice.pk).update(grand_total=Decimal("9999"))
        results = {result["name"]: result for result in check_company(self.company)}
        self.assertFalse(results["I6"]["ok"])

    def test_command_exits_clean_on_consistent_books(self):
        call_command("check_consistency")

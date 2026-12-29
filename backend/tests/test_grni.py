"""Scenario 12: goods received before the invoice, then the invoice closes GRNI."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.services import trial_balance
from apps.stock.grni import clear_grni, receive_without_invoice
from apps.stock.models import Item, Warehouse

from .factories import make_company

D = date(2026, 12, 20)


class GrniTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي")
        self.item = Item.objects.create(company=self.company, code="SKU-G", name="بضاعة مستلمة")

    def test_receipt_opens_grni_and_the_invoice_closes_it(self):
        posting, total = receive_without_invoice(
            self.company,
            lines=[{"item": self.item, "warehouse": self.store, "qty": "10", "rate": "100"}],
            posting_date=D, supplier_name="مورد الأمل",
        )
        self.assertEqual(total, Decimal("1000.0000"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("10.0000"))

        report = trial_balance(self.company)
        grni_row = next(row for row in report["rows"] if row["account__code"] == "2106")
        self.assertEqual(grni_row["closing"], Decimal("-1000.0000"))

        clear_grni(self.company, amount=total, posting_date=D, supplier_name="مورد الأمل")
        report = trial_balance(self.company)
        grni_row = next(row for row in report["rows"] if row["account__code"] == "2106")
        payable_row = next(row for row in report["rows"] if row["account__code"] == "210101")
        self.assertEqual(grni_row["closing"], Decimal("0.0000"))
        self.assertEqual(payable_row["closing"], Decimal("-1000.0000"))
        self.assertTrue(report["balanced"])

"""Scenario 13: a purchase return leaves stock at the entry cost."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.services import trial_balance
from apps.stock.models import Item, Warehouse
from apps.stock.purchases import return_purchase
from apps.stock.services import receive

from .factories import make_company

D = date(2026, 12, 20)


class PurchaseReturnTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي")
        self.item = Item.objects.create(company=self.company, code="SKU-R", name="بضاعة مرتجعة")
        receive(self.company, item=self.item, warehouse=self.store, qty="10", rate="100",
                posting_date=D, remarks="استلام أصلي")

    def test_return_exits_at_entry_cost_not_return_price(self):
        posting, cost_value = return_purchase(
            self.company, item=self.item, warehouse=self.store, qty="2",
            entry_cost="100", return_price="120", posting_date=D, supplier_name="مورد الأمل",
        )
        self.assertEqual(cost_value, Decimal("200.0000"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("8.0000"))
        self.assertEqual(self.item.stock_value, Decimal("800.0000"))

        report = trial_balance(self.company)
        stock_row = next(row for row in report["rows"] if row["account__code"] == "110401")
        self.assertEqual(stock_row["credit"], Decimal("200.0000"))
        difference = next(row for row in report["rows"] if row["account__code"] == "5106")
        self.assertEqual(difference["credit"], Decimal("40.0000"))
        self.assertTrue(report["balanced"])

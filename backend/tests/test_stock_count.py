"""Scenario 25: a stock count that differs from the books."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.stock.models import Item, Warehouse
from apps.stock.services import StockError, adjust, receive

from .factories import make_company

D = date(2026, 12, 20)


class StockCountTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي")
        self.item = Item.objects.create(company=self.company, code="SKU-3", name="صنف للجرد")
        receive(self.company, item=self.item, warehouse=self.store, qty="10", rate="50", posting_date=D)

    def test_shortfall_creates_an_adjustment(self):
        entry, value_change = adjust(self.company, item=self.item, warehouse=self.store,
                                     counted_qty="8", posting_date=D)
        self.assertEqual(entry.qty_change, Decimal("-2.0000"))
        self.assertEqual(value_change, Decimal("-100.0000"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("8.0000"))
        self.assertEqual(self.item.stock_value, Decimal("400.0000"))

    def test_surplus_creates_an_adjustment(self):
        entry, value_change = adjust(self.company, item=self.item, warehouse=self.store,
                                     counted_qty="12", posting_date=D)
        self.assertEqual(entry.qty_change, Decimal("2.0000"))
        self.assertEqual(value_change, Decimal("100.0000"))

    def test_matching_count_is_refused(self):
        with self.assertRaises(StockError) as ctx:
            adjust(self.company, item=self.item, warehouse=self.store, counted_qty="10", posting_date=D)
        self.assertEqual(ctx.exception.code, "NO_DIFFERENCE")

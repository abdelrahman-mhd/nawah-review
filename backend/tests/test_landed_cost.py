"""Scenario 11: a purchase with shipping lands at the full cost per unit."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.stock.landed_cost import allocate_charges, post_landed_receipt
from apps.stock.models import Item, Warehouse
from apps.stock.services import StockError

from .factories import make_company

D = date(2026, 12, 20)


class LandedCostTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي")
        self.item = Item.objects.create(company=self.company, code="SKU-9", name="صنف مستورد")

    def test_charges_are_spread_by_value(self):
        second = Item.objects.create(company=self.company, code="SKU-10", name="صنف ثانٍ")
        rows = allocate_charges(
            [{"item": self.item, "warehouse": self.store, "qty": "10", "rate": "100"},
             {"item": second, "warehouse": self.store, "qty": "10", "rate": "300"}],
            [{"name": "شحن", "amount": "400"}],
        )
        self.assertEqual(rows[0]["charge_share"], Decimal("100.0000"))
        self.assertEqual(rows[1]["charge_share"], Decimal("300.0000"))
        self.assertEqual(sum(row["charge_share"] for row in rows), Decimal("400.0000"))

    def test_scenario_11_landed_rate_and_inventory_value(self):
        posting, allocation = post_landed_receipt(
            self.company,
            lines=[{"item": self.item, "warehouse": self.store, "qty": "10", "rate": "100"}],
            charges=[{"name": "شحن", "amount": "500"}],
            posting_date=D, supplier_name="مورد الأمل",
        )
        self.item.refresh_from_db()
        self.assertEqual(allocation[0]["landed_rate"], Decimal("150.0000"))
        self.assertEqual(self.item.valuation_rate, Decimal("150.0000"))
        self.assertEqual(self.item.stock_value, Decimal("1500.0000"))
        self.assertEqual(posting.total_debit, Decimal("1500.0000"))

    def test_zero_valued_lines_are_refused(self):
        with self.assertRaises(StockError):
            allocate_charges([{"item": self.item, "warehouse": self.store, "qty": "1", "rate": "0"}],
                             [{"name": "شحن", "amount": "100"}])

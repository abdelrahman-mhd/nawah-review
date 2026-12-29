"""Stock valuation: weighted average, COGS, transfers and the negative-stock policy (21, 23, 24)."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.stock.models import Item, Warehouse
from apps.stock.services import StockError, issue, receive

from .factories import make_company

D = date(2026, 12, 20)


class StockTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي", is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-1", name="صنف تجريبي")

    def test_scenario_21_weighted_average_and_cogs(self):
        receive(self.company, item=self.item, warehouse=self.store, qty="10", rate="100",
                posting_date=D)
        receive(self.company, item=self.item, warehouse=self.store, qty="5", rate="250",
                posting_date=D)
        # 10 x 100 + 5 x 250 = 2250 for 15 units -> 150 average
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("15.0000"))
        self.assertEqual(self.item.valuation_rate, Decimal("150.0000"))

        entry, cogs = issue(self.company, item=self.item, warehouse=self.store, qty="5",
                            posting_date=D)
        self.assertEqual(cogs, Decimal("750.0000"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("10.0000"))
        self.assertEqual(self.item.stock_value, Decimal("1500.0000"))
        self.assertEqual(entry.rate, Decimal("150.0000"))

    def test_scenario_23_negative_stock_is_refused(self):
        receive(self.company, item=self.item, warehouse=self.store, qty="3", rate="100",
                posting_date=D)
        with self.assertRaises(StockError) as ctx:
            issue(self.company, item=self.item, warehouse=self.store, qty="5", posting_date=D)
        self.assertEqual(ctx.exception.code, "NEGATIVE_STOCK")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("3.0000"))

    def test_scenario_24_transfer_between_warehouses_keeps_the_value(self):
        second = Warehouse.objects.create(company=self.company, name="فرع الإسكندرية")
        receive(self.company, item=self.item, warehouse=self.store, qty="4", rate="125",
                posting_date=D)
        out, cogs = issue(self.company, item=self.item, warehouse=self.store, qty="2",
                          posting_date=D, remarks="تحويل")
        receive(self.company, item=self.item, warehouse=second, qty="2", rate="125",
                posting_date=D, remarks="تحويل")
        self.assertEqual(cogs, Decimal("250.0000"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("4.0000"))
        self.assertEqual(self.item.stock_value, Decimal("500.0000"))

    def test_item_totals_always_match_the_ledger(self):
        receive(self.company, item=self.item, warehouse=self.store, qty="7", rate="33.5",
                posting_date=D)
        issue(self.company, item=self.item, warehouse=self.store, qty="2", posting_date=D)
        self.item.refresh_from_db()
        expected_value = Decimal("7") * Decimal("33.5") - Decimal("2") * Decimal("33.5")
        self.assertEqual(self.item.stock_value, expected_value.quantize(Decimal("0.0001")))


class CostOfGoodsTests(TransactionTestCase):
    """Selling a stocked item posts inventory -> COGS at the moving average."""
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي", is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-2", name="بضاعة للبيع")
        receive(self.company, item=self.item, warehouse=self.store, qty="15", rate="150",
                posting_date=D)

    def test_sale_issues_stock_and_posts_cogs(self):
        from apps.ledger.invoicing import create_invoice, post_invoice
        from apps.ledger.services import trial_balance

        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[{"description": "بيع", "quantity": "5", "unit_price": "300",
                    "item": self.item, "warehouse": self.store}],
        )
        post_invoice(invoice)
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("10.0000"))
        self.assertEqual(self.item.stock_value, Decimal("1500.0000"))

        report = trial_balance(self.company)
        cogs = next(row for row in report["rows"] if row["account__code"] == "5101")
        self.assertEqual(cogs["debit"], Decimal("750.0000"))
        stock = next(row for row in report["rows"] if row["account__code"] == "110401")
        self.assertEqual(stock["credit"], Decimal("750.0000"))
        self.assertTrue(report["balanced"])

    def test_sale_beyond_stock_is_refused_and_nothing_posts(self):
        from apps.ledger.invoicing import create_invoice, post_invoice
        from apps.ledger.services import PostingError

        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[{"description": "بيع", "quantity": "99", "unit_price": "300",
                    "item": self.item, "warehouse": self.store}],
        )
        with self.assertRaises(PostingError) as ctx:
            post_invoice(invoice)
        self.assertEqual(ctx.exception.code, "NEGATIVE_STOCK")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "draft")


class BackdatedTests(TransactionTestCase):
    """Scenario 22: backdated movements are refused unless explicitly allowed."""
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي")
        self.item = Item.objects.create(company=self.company, code="SKU-4", name="صنف")
        receive(self.company, item=self.item, warehouse=self.store, qty="5", rate="100",
                posting_date=D)

    def test_backdated_receipt_is_refused(self):
        with self.assertRaises(StockError) as ctx:
            receive(self.company, item=self.item, warehouse=self.store, qty="2", rate="120",
                    posting_date=date(2026, 12, 1))
        self.assertEqual(ctx.exception.code, "BACKDATED_ENTRY")

    def test_backdated_issue_is_refused(self):
        with self.assertRaises(StockError) as ctx:
            issue(self.company, item=self.item, warehouse=self.store, qty="1",
                  posting_date=date(2026, 12, 1))
        self.assertEqual(ctx.exception.code, "BACKDATED_ENTRY")

    def test_explicitly_allowed_backdating_goes_through(self):
        entry = receive(self.company, item=self.item, warehouse=self.store, qty="2", rate="120",
                        posting_date=date(2026, 12, 1), allow_backdated=True)
        self.assertEqual(entry.qty_change, Decimal("2.0000"))

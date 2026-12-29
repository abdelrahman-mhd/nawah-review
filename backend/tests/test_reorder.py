"""المهمة ١٤: حد إعادة الطلب وتقرير «أصناف هتنقص»."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership
from apps.ledger.services import PostingError
from apps.stock.models import Item, Warehouse
from apps.stock.reorder import below_level, set_level, summary
from apps.stock.services import issue, receive

from .factories import make_company, make_user

D = date(2026, 12, 27)


class ReorderTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن", is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-L", name="ورق A4",
                                        uom="قطعة")
        self.other = Item.objects.create(company=self.company, code="SKU-M", name="حبر",
                                         uom="علبة")
        receive(self.company, item=self.item, warehouse=self.store, qty="50", rate="10",
                posting_date=D, voucher_type="Opening", voucher_id="OPEN-1")
        receive(self.company, item=self.other, warehouse=self.store, qty="9", rate="100",
                posting_date=D, voucher_type="Opening", voucher_id="OPEN-2")

    def test_item_above_the_level_is_not_listed(self):
        set_level(self.item, level="10")
        self.assertEqual(below_level(self.company), [])

    def test_item_dropping_under_the_level_shows_the_same_day(self):
        set_level(self.item, level="10", qty="0")
        issue(self.company, item=self.item, warehouse=self.store, qty="42", posting_date=D,
              voucher_type="Sales Invoice", voucher_id="INV-9")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("8.0000"))
        rows = below_level(self.company)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["item"].pk, self.item.pk)
        self.assertEqual(row["on_hand"], Decimal("8.0000"))
        self.assertEqual(row["deficit"], Decimal("2.0000"))
        self.assertEqual(row["suggested"], Decimal("2.0000"))

    def test_level_of_zero_means_no_alert(self):
        self.assertEqual(below_level(self.company), [])

    def test_suggested_quantity_uses_the_configured_order_qty(self):
        set_level(self.item, level="60", qty="100")
        rows = below_level(self.company)
        self.assertEqual(rows[0]["suggested"], Decimal("100.0000"))
        self.assertEqual(rows[0]["deficit"], Decimal("10.0000"))

    def test_summary_totals_the_estimated_order_value(self):
        set_level(self.item, level="60", qty="40")   # 40 × 10
        set_level(self.other, level="10", qty="0")    # deficit 1 × 100
        report = summary(self.company)
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["total_value"], Decimal("500.0000"))

    def test_negative_level_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            set_level(self.item, level="-1")
        self.assertEqual(ctx.exception.code, "INVALID_LEVEL")
        with self.assertRaises(PostingError) as ctx:
            set_level(self.item, level="5", qty="-3")
        self.assertEqual(ctx.exception.code, "INVALID_LEVEL")

    def test_non_numeric_level_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            set_level(self.item, level="عشرة")
        self.assertEqual(ctx.exception.code, "INVALID_LEVEL")


class ReorderPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        self.company, _ = make_company()
        self.user = make_user("ro-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")
        self.store = Warehouse.objects.create(company=self.company, name="المخزن",
                                              is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-RP", name="شريط لاصق",
                                        uom="لفة")
        receive(self.company, item=self.item, warehouse=self.store, qty="3", rate="20",
                posting_date=D, voucher_type="Opening", voucher_id="OPEN-3")

    def test_page_sets_the_level_and_lists_the_item(self):
        self.assertEqual(self.client.get("/reports/reorder/").status_code, 200)
        self.client.post("/reports/reorder/", {"item": str(self.item.id), "level": "10"})
        self.item.refresh_from_db()
        self.assertEqual(self.item.reorder_level, Decimal("10.0000"))
        page = self.client.get("/reports/reorder/")
        self.assertContains(page, "شريط لاصق")
        self.assertContains(page, "7.00")  # النقص

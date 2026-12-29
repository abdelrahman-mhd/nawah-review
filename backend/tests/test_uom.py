"""المهمة ١٣: وحدات القياس والتحويل — شراء بالكرتونة وبيع بالقطعة على نفس الرصيد."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership
from apps.ledger.services import PostingError, trial_balance
from apps.stock.grni import GRNI_CODE
from apps.stock.models import Item, StockReceipt, Warehouse
from apps.stock.receipts import create_receipt, post_receipt
from apps.stock.services import issue
from apps.stock.uom import add_factor, from_base, to_base, unit_factor, units_of

from .factories import make_company, make_user, enable_apps

D = date(2026, 12, 26)


class UomTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي",
                                              is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-U", name="ورق A4",
                                        uom="قطعة")
        self.carton = add_factor(self.item, name="كرتونة", factor="12")

    def test_factor_definition_and_refusals(self):
        self.assertEqual(unit_factor(self.item, "كرتونة"), Decimal("12.0000"))
        self.assertEqual(unit_factor(self.item, "قطعة"), Decimal("1"))
        self.assertEqual(unit_factor(self.item, ""), Decimal("1"))
        with self.assertRaises(PostingError) as ctx:
            add_factor(self.item, name="كرتونة", factor="6")
        self.assertEqual(ctx.exception.code, "UOM_NAME_TAKEN")
        with self.assertRaises(PostingError) as ctx:
            add_factor(self.item, name="كرتونة", factor="6")
        self.assertEqual(ctx.exception.code, "UOM_NAME_TAKEN")
        with self.assertRaises(PostingError) as ctx:
            add_factor(self.item, name="بالتة", factor="0")
        self.assertEqual(ctx.exception.code, "INVALID_FACTOR")
        with self.assertRaises(PostingError) as ctx:
            add_factor(self.item, name="قطعة", factor="1")
        self.assertEqual(ctx.exception.code, "UOM_IS_BASE")

    def test_unknown_unit_is_refused_with_an_arabic_message(self):
        with self.assertRaises(PostingError) as ctx:
            unit_factor(self.item, "بالتة")
        self.assertEqual(ctx.exception.code, "UOM_NOT_DEFINED")
        self.assertIn("غير معرّفة", ctx.exception.message)

    def test_conversions_round_trip(self):
        self.assertEqual(to_base(self.item, "كرتونة", "3"), Decimal("36.0000"))
        self.assertEqual(from_base(self.item, "كرتونة", "36"), Decimal("3.0000"))
        self.assertEqual(units_of(self.item)[1][0], "كرتونة")

    def test_buying_by_carton_and_selling_by_piece_share_one_balance(self):
        receipt = create_receipt(
            self.company, receipt_date=D, supplier_name="مورد الورق",
            lines=[{"item": self.item, "warehouse": self.store, "uom": "كرتونة",
                    "qty": "3", "rate": "120"}],
        )
        line = receipt.lines.get()
        self.assertEqual(line.qty, Decimal("36.0000"))
        self.assertEqual(line.entered_qty, Decimal("3.0000"))
        self.assertEqual(line.uom, "كرتونة")
        self.assertEqual(line.rate, Decimal("10.0000"))
        self.assertEqual(receipt.total, Decimal("360.0000"))

        post_receipt(receipt)
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("36.0000"))
        self.assertEqual(self.item.stock_value, Decimal("360.0000"))

        issue(self.company, item=self.item, warehouse=self.store, qty="5", posting_date=D,
              voucher_type="Sales Invoice", voucher_id="INV-1")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("31.0000"))
        self.assertEqual(from_base(self.item, "كرتونة", self.item.qty_on_hand),
                         Decimal("2.5833"))

        report = trial_balance(self.company)
        grni = next(row for row in report["rows"] if row["account__code"] == GRNI_CODE)
        self.assertEqual(grni["closing"], Decimal("-360.0000"))
        self.assertTrue(report["balanced"])

    def test_receipt_with_an_undefined_unit_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            create_receipt(
                self.company, receipt_date=D, supplier_name="مورد",
                lines=[{"item": self.item, "warehouse": self.store, "uom": "بالتة",
                        "qty": "1", "rate": "1000"}],
            )
        self.assertEqual(ctx.exception.code, "UOM_NOT_DEFINED")
        self.assertFalse(StockReceipt.objects.filter(company=self.company).exists())


class UomPagesTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        self.company, _ = make_company()
        self.user = make_user("uom-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        enable_apps(self.company, 'inventory', 'purchasing')
        self.client.post(f"/company/switch/{self.company.id}/")
        self.store = Warehouse.objects.create(company=self.company, name="المخزن", is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-PG", name="كرتونة ورق",
                                        uom="قطعة")

    def test_units_page_adds_a_factor(self):
        self.assertEqual(self.client.get("/settings/uoms/").status_code, 200)
        self.client.post("/settings/uoms/", {"item": str(self.item.id), "name": "كرتونة",
                                            "factor": "12"})
        self.assertTrue(self.item.uom_factors.filter(name="كرتونة", factor=Decimal("12")).exists())
        page = self.client.get("/settings/uoms/")
        self.assertContains(page, "كرتونة")

    def test_receipt_page_converts_the_entered_unit(self):
        self.client.post("/settings/uoms/", {"item": str(self.item.id), "name": "كرتونة",
                                            "factor": "12"})
        response = self.client.post("/stock-receipts/", {
            "supplier_name": "مورد الوحدات", "receipt_date_text": "26/12/2026",
            "item[]": [str(self.item.id)], "uom[]": ["كرتونة"],
            "qty[]": ["2"], "rate[]": ["240"],
        })
        self.assertEqual(response.status_code, 302)
        receipt = StockReceipt.objects.filter(company=self.company).latest("id")
        self.assertEqual(receipt.total, Decimal("480.0000"))
        self.client.post(f"/stock-receipts/{receipt.id}/post/")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("24.0000"))

    def test_stock_page_shows_the_unit_badge(self):
        self.client.post("/settings/uoms/", {"item": str(self.item.id), "name": "كرتونة",
                                            "factor": "12"})
        page = self.client.get("/stock/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "كرتونة × 12.00")

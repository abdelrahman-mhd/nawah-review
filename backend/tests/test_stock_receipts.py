"""المهمة ١١: استلام بضاعة كمستند يغذي GRNI.

معيار الإنجاز: «استلام ثم فاتورة: لا ازدواج في المخزون ولا في الالتزام».
"""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.services import PostingError, trial_balance
from apps.stock.grni import GRNI_CODE
from apps.stock.models import Item, StockReceipt, Warehouse
from apps.stock.receipts import create_receipt, invoice_receipt, post_receipt

from .factories import make_company, enable_apps

D = date(2026, 12, 22)


def _row(report, code):
    return next((row for row in report["rows"] if row["account__code"] == code), None)


class StockReceiptTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي",
                                              is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-R", name="بضاعة مستلمة")

    def _receipt(self, qty="10", rate="100", supplier="مورد الأمل"):
        return create_receipt(
            self.company, receipt_date=D, supplier_name=supplier,
            lines=[{"item": self.item, "warehouse": self.store, "qty": qty, "rate": rate}],
        )

    def test_draft_receipt_touches_neither_stock_nor_ledger(self):
        receipt = self._receipt()
        self.assertEqual(receipt.status, "draft")
        self.assertTrue(receipt.doc_number.startswith("GRN-"))
        self.assertEqual(receipt.total, Decimal("1000.0000"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("0.0000"))
        report = trial_balance(self.company)
        self.assertIsNone(_row(report, GRNI_CODE))

    def test_posting_receipt_adds_stock_once_and_opens_grni(self):
        receipt = self._receipt()
        posting, total = post_receipt(receipt)
        self.assertEqual(total, Decimal("1000.0000"))
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, "posted")
        self.assertEqual(receipt.posting_id, posting.id)
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("10.0000"))
        self.assertEqual(_row(trial_balance(self.company), GRNI_CODE)["closing"],
                         Decimal("-1000.0000"))

    def test_posting_twice_is_refused_and_stock_does_not_double(self):
        receipt = self._receipt()
        post_receipt(receipt)
        receipt.refresh_from_db()
        with self.assertRaises(PostingError) as ctx:
            post_receipt(receipt)
        self.assertEqual(ctx.exception.code, "RECEIPT_ALREADY_POSTED")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("10.0000"))
        report = trial_balance(self.company)
        self.assertEqual(_row(report, GRNI_CODE)["closing"], Decimal("-1000.0000"))

    def test_invoice_moves_liability_without_touching_stock(self):
        receipt = self._receipt()
        post_receipt(receipt)
        receipt.refresh_from_db()
        invoice_receipt(receipt, invoice_number="INV-77", invoice_date=D)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, "invoiced")
        self.assertEqual(receipt.invoice_number, "INV-77")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("10.0000"))
        report = trial_balance(self.company)
        self.assertEqual(_row(report, GRNI_CODE)["closing"], Decimal("0.0000"))
        self.assertEqual(_row(report, "210101")["closing"], Decimal("-1000.0000"))
        self.assertTrue(report["balanced"])

    def test_invoice_twice_is_refused_and_payable_does_not_double(self):
        receipt = self._receipt()
        post_receipt(receipt)
        receipt.refresh_from_db()
        invoice_receipt(receipt, invoice_number="INV-78", invoice_date=D)
        receipt.refresh_from_db()
        with self.assertRaises(PostingError) as ctx:
            invoice_receipt(receipt, invoice_number="INV-78", invoice_date=D)
        self.assertEqual(ctx.exception.code, "RECEIPT_ALREADY_INVOICED")
        report = trial_balance(self.company)
        self.assertEqual(_row(report, "210101")["closing"], Decimal("-1000.0000"))
        self.assertEqual(_row(report, GRNI_CODE)["closing"], Decimal("0.0000"))

    def test_invoice_before_posting_is_refused(self):
        receipt = self._receipt()
        with self.assertRaises(PostingError) as ctx:
            invoice_receipt(receipt, invoice_number="INV-79", invoice_date=D)
        self.assertEqual(ctx.exception.code, "RECEIPT_NOT_POSTED")

    def test_invoice_with_vat_clears_grni_and_carries_the_tax(self):
        receipt = self._receipt()
        post_receipt(receipt)
        receipt.refresh_from_db()
        invoice_receipt(receipt, invoice_number="INV-80", invoice_date=D,
                        vat_amount=Decimal("140"))
        receipt.refresh_from_db()
        self.assertEqual(receipt.vat_amount, Decimal("140.0000"))
        self.assertEqual(receipt.total_with_vat, Decimal("1140.0000"))
        report = trial_balance(self.company)
        self.assertEqual(_row(report, GRNI_CODE)["closing"], Decimal("0.0000"))
        self.assertEqual(_row(report, "210101")["closing"], Decimal("-1140.0000"))
        tax = next(a for a in self.chart.values() if a.account_type == "tax" and not a.is_group)
        self.assertEqual(_row(report, tax.code)["closing"], Decimal("140.0000"))
        self.assertTrue(report["balanced"])

    def test_receipt_without_lines_or_with_zero_qty_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            create_receipt(self.company, receipt_date=D, supplier_name="مورد", lines=[])
        self.assertEqual(ctx.exception.code, "EMPTY_RECEIPT")
        with self.assertRaises(PostingError) as ctx:
            self._receipt(qty="0")
        self.assertEqual(ctx.exception.code, "INVALID_QUANTITY")


class StockReceiptPagesTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        from apps.core.models import Membership
        from tests.factories import make_user

        self.company, self.chart = make_company()
        self.user = make_user("grn-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        enable_apps(self.company, 'purchasing')
        self.client.post(f"/company/switch/{self.company.id}/")
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي",
                                              is_default=True)
        self.item = Item.objects.create(company=self.company, code="SKU-P", name="صنف للشاشة")

    def test_list_and_detail_pages_render(self):
        receipt = create_receipt(
            self.company, receipt_date=D, supplier_name="مورد الشاشة",
            lines=[{"item": self.item, "warehouse": self.store, "qty": "2", "rate": "50"}],
        )
        self.assertEqual(self.client.get("/stock-receipts/").status_code, 200)
        detail = self.client.get(f"/stock-receipts/{receipt.id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, receipt.doc_number)

    def test_create_post_and_invoice_through_the_pages(self):
        response = self.client.post("/stock-receipts/", {
            "supplier_name": "مورد الصفحة", "receipt_date_text": "22/12/2026",
            "item[]": [str(self.item.id), ""], "qty[]": ["3", ""], "rate[]": ["40", ""],
        })
        self.assertEqual(response.status_code, 302)
        receipt = StockReceipt.objects.filter(company=self.company).latest("id")
        self.assertEqual(receipt.total, Decimal("120.0000"))

        self.client.post(f"/stock-receipts/{receipt.id}/post/")
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, "posted")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("3.0000"))

        self.client.post(f"/stock-receipts/{receipt.id}/invoice/", {
            "invoice_number": "INV-900", "invoice_date_text": "22/12/2026", "vat_amount": "0",
        })
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, "invoiced")
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("3.0000"))
        report = trial_balance(self.company)
        self.assertEqual(_row(report, GRNI_CODE)["closing"], Decimal("0.0000"))
        self.assertTrue(report["balanced"])

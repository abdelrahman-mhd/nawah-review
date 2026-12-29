"""المرتجع: البضاعة ترجع للمخزن، وتكلفة المبيعات تتعكس، والضريبة لكل بند."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import GLEntry, Invoice, Posting
from apps.ledger.returns import return_invoice
from apps.stock.models import Item, StockLedgerEntry, Warehouse
from apps.stock.services import receive

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class ReturnStockTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company("شركة المرتجعات")
        self.owner = make_user("ret-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.warehouse = Warehouse.objects.create(company=self.company, name="الرئيسي", is_default=True)
        self.item = Item.objects.create(company=self.company, code="P-9", name="شاي", uom="علبة")
        receive(self.company, item=self.item, warehouse=self.warehouse, qty=Decimal("50"),
                rate=Decimal("80"), posting_date=date(2026, 12, 1))
        self.invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=date(2026, 12, 10),
            lines=[{"description": "شاي", "quantity": "10", "unit_price": "120",
                    "item": self.item, "warehouse": self.warehouse}],
        )
        post_invoice(self.invoice, actor=self.owner)

    def _cogs_balance(self):
        entries = GLEntry.objects.filter(company=self.company, account__code="5101")
        return sum(e.debit - e.credit for e in entries)

    def test_the_sale_moved_the_stock_and_booked_cogs(self):
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("40.0000"))
        self.assertEqual(self._cogs_balance(), Decimal("800.0000"))

    def test_a_full_return_puts_the_goods_back_and_zeroes_cogs(self):
        return_invoice(self.invoice, actor=self.owner, reason="مرتجع كامل")
        self.invoice.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.invoice.status, "returned")
        self.assertEqual(self.item.qty_on_hand, Decimal("50.0000"))
        self.assertEqual(self._cogs_balance(), Decimal("0.0000"))
        back = StockLedgerEntry.objects.filter(
            item=self.item, voucher_type="Credit Note", qty_change__gt=0
        ).get()
        self.assertEqual(back.qty_change, Decimal("10.0000"))
        self.assertEqual(back.rate, Decimal("80.0000"))
        # كل بند اتعلّم إنه رجع بالكامل
        self.assertEqual(self.invoice.lines.first().returned_qty, Decimal("10.0000"))

    def test_a_partial_return_returns_only_the_returned_quantity(self):
        line = self.invoice.lines.first()
        return_invoice(self.invoice, lines=[(line.id, "4")], actor=self.owner, reason="مرتجع جزئي")
        self.invoice.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.invoice.status, "partially_returned")
        self.assertEqual(self.item.qty_on_hand, Decimal("44.0000"))
        # 4 × 80 = 320 رجعت من التكلفة
        self.assertEqual(self._cogs_balance(), Decimal("480.0000"))
        self.assertEqual(self.invoice.lines.first().returned_qty, Decimal("4.0000"))

    def test_the_partial_return_credits_the_sales_returns_account(self):
        line = self.invoice.lines.first()
        return_invoice(self.invoice, lines=[(line.id, "5")], actor=self.owner, reason="خصم لاحق")
        returns_account = GLEntry.objects.filter(company=self.company, account__code="4102")
        self.assertTrue(returns_account.exists())
        self.assertEqual(sum(e.debit - e.credit for e in returns_account), Decimal("600.0000"))

    def test_the_partial_return_uses_each_lines_own_tax_rate(self):
        mixed = create_invoice(
            self.company, customer_name="عميل مختلط", posting_date=date(2026, 12, 12),
            lines=[
                {"description": "بند ١٤٪", "quantity": "1", "unit_price": "1000", "tax_rate": "0.14"},
                {"description": "بند معفى", "quantity": "1", "unit_price": "1000", "tax_rate": "0"},
            ],
        )
        post_invoice(mixed, actor=self.owner)
        exempt_line = mixed.lines.order_by("line_no").last()
        return_invoice(mixed, lines=[(exempt_line.id, "1")], actor=self.owner, reason="مرتجع")
        mixed.refresh_from_db()
        # البند المعفى: 1000 صافي وبلا ضريبة
        self.assertEqual(Decimal(mixed.returned_total), Decimal("1000.0000"))

    def test_a_return_on_an_invoice_without_stock_items_still_posts(self):
        service = Item.objects.create(company=self.company, code="S-9", name="خدمة",
                                      is_stock_item=False)
        plain = create_invoice(
            self.company, customer_name="عميل خدمة", posting_date=date(2026, 12, 15),
            lines=[{"description": "خدمة", "quantity": "1", "unit_price": "500",
                    "item": service}],
        )
        post_invoice(plain, actor=self.owner)
        return_invoice(plain, actor=self.owner, reason="إلغاء")
        plain.refresh_from_db()
        self.assertEqual(plain.status, "returned")
        self.assertFalse(StockLedgerEntry.objects.filter(item=service).exists())

    def test_the_consistency_check_still_passes_after_a_return(self):
        from apps.ledger.consistency import check_company

        return_invoice(self.invoice, actor=self.owner, reason="مرتجع كامل")
        failing = [c for c in check_company(self.company) if not c["ok"]]
        self.assertEqual(failing, [])

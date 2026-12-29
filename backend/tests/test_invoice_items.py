"""فاتورة البيع من الشاشة: صنف ومخزن، خصم المخزون، وCOGS عند الترحيل."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.ledger.invoicing import post_invoice
from apps.ledger.models import Invoice
from apps.parties.models import Party
from apps.stock.models import Item, StockLedgerEntry, Warehouse
from apps.stock.services import receive

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class InvoiceItemFormTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company("شركة الأصناف")
        self.owner = make_user("items-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.warehouse = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي", is_default=True)
        self.other = Warehouse.objects.create(company=self.company, name="فرع المعادي")
        self.item = Item.objects.create(company=self.company, code="P-1", name="بن سادة", uom="كجم")
        self.service = Item.objects.create(company=self.company, code="S-1", name="خدمة توصيل",
                                           is_stock_item=False)
        self.party = Party.objects.create(company=self.company, kind="customer", name="شركة النور")
        receive(self.company, item=self.item, warehouse=self.warehouse, qty=Decimal("20"),
                rate=Decimal("100"), posting_date=date(2026, 12, 1))

    def _payload(self, item_id=None, warehouse_id=None, price="150", qty="5"):
        return {
            "posting_date_text": "29/12/2026",
            "kind": "sales",
            "party": str(self.party.id),
            "customer_name": "",
            "item[]": [str(item_id or self.item.id)],
            "warehouse[]": [str(warehouse_id or self.warehouse.id)],
            "description[]": [""],
            "quantity[]": [qty],
            "unit_price[]": [price],
        }

    def test_the_form_offers_items_warehouses_and_parties(self):
        page = self.client.get(reverse("invoice_create"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "بن سادة")
        self.assertContains(page, "المخزن الرئيسي")
        self.assertContains(page, "شركة النور")

    def test_saving_the_form_stores_the_item_and_the_warehouse(self):
        self.client.post(reverse("invoice_create"), self._payload())
        invoice = Invoice.objects.get(company=self.company)
        line = invoice.lines.first()
        self.assertEqual(line.item_id, self.item.id)
        self.assertEqual(line.warehouse_id, self.warehouse.id)
        self.assertEqual(invoice.party_id, self.party.id)
        self.assertEqual(invoice.customer_name, "شركة النور")

    def test_posting_from_the_form_reduces_stock_and_books_cogs(self):
        self.client.post(reverse("invoice_create"), self._payload(qty="5", price="150"))
        invoice = Invoice.objects.get(company=self.company)
        post_invoice(invoice, actor=self.owner)
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("15.0000"))
        movement = StockLedgerEntry.objects.filter(item=self.item, qty_change__lt=0).get()
        self.assertEqual(movement.qty_change, Decimal("-5.0000"))
        # 5 × 100 = 500 تكلفة مبيعات
        from apps.ledger.models import GLEntry

        cogs = GLEntry.objects.filter(company=self.company, account__code="5101")
        self.assertEqual(sum(e.debit - e.credit for e in cogs), Decimal("500.0000"))

    def test_a_stock_item_without_any_warehouse_is_refused_with_a_clear_message(self):
        Warehouse.objects.update(is_default=False)
        payload = self._payload()
        payload["warehouse[]"] = [""]
        payload["warehouse"] = ""
        response = self.client.post(reverse("invoice_create"), payload, follow=True)
        self.assertContains(response, "صنف مخزون")
        self.assertFalse(Invoice.objects.filter(company=self.company).exists())

    def test_the_default_warehouse_is_used_when_the_line_leaves_it_empty(self):
        payload = self._payload()
        payload["warehouse[]"] = [""]
        payload["warehouse"] = str(self.warehouse.id)
        self.client.post(reverse("invoice_create"), payload)
        invoice = Invoice.objects.get(company=self.company)
        self.assertEqual(invoice.lines.first().warehouse_id, self.warehouse.id)

    def test_a_service_line_moves_no_stock(self):
        self.client.post(reverse("invoice_create"),
                         self._payload(item_id=self.service.id, warehouse_id="", qty="1", price="300"))
        invoice = Invoice.objects.get(company=self.company)
        post_invoice(invoice, actor=self.owner)
        self.assertFalse(StockLedgerEntry.objects.filter(item=self.service).exists())
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("20.0000"))

    def test_another_warehouse_can_be_chosen_per_line(self):
        receive(self.company, item=self.item, warehouse=self.other, qty=Decimal("4"),
                rate=Decimal("120"), posting_date=date(2026, 12, 1))
        self.client.post(reverse("invoice_create"),
                         self._payload(warehouse_id=self.other.id, qty="4"))
        invoice = Invoice.objects.get(company=self.company)
        post_invoice(invoice, actor=self.owner)
        movement = StockLedgerEntry.objects.filter(item=self.item, warehouse=self.other,
                                                    qty_change__lt=0).get()
        self.assertEqual(movement.qty_change, Decimal("-4.0000"))

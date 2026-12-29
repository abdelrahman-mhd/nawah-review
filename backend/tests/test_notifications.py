"""المهمة ١٥: التنبيهات الداخلية — الجرس والرابط للمستند."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership, Notification
from apps.core.notifications import check_reorder_levels, mark_all_read, notify, unread_count
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.stock.models import Item, Warehouse
from apps.stock.receipts import create_receipt
from apps.stock.services import receive

from .factories import make_company, make_user, enable_apps

D = date(2026, 12, 28)


class NotificationServiceTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.other, _ = make_company("شركة تانية")

    def test_notify_creates_one_unread_notification(self):
        note = notify(self.company, kind="invoice", title="اعتُمدت الفاتورة INV-1",
                      body="عميل", url="/invoices/1/")
        self.assertFalse(note.is_read)
        self.assertEqual(unread_count(self.company), 1)

    def test_same_unread_event_is_not_duplicated(self):
        for _ in range(3):
            notify(self.company, kind="invoice", title="اعتُمدت الفاتورة INV-1", url="/invoices/1/")
        self.assertEqual(unread_count(self.company), 1)
        mark_all_read(self.company)
        notify(self.company, kind="invoice", title="اعتُمدت الفاتورة INV-1", url="/invoices/1/")
        self.assertEqual(unread_count(self.company), 1)

    def test_mark_all_read_clears_the_count(self):
        notify(self.company, kind="other", title="أ")
        notify(self.company, kind="other", title="ب")
        self.assertEqual(unread_count(self.company), 2)
        mark_all_read(self.company)
        self.assertEqual(unread_count(self.company), 0)

    def test_counts_are_per_company(self):
        notify(self.other, kind="other", title="تنبيه الشركة التانية")
        self.assertEqual(unread_count(self.company), 0)

    def test_reorder_check_creates_a_notification_with_the_report_link(self):
        store = Warehouse.objects.create(company=self.company, name="المخزن", is_default=True)
        item = Item.objects.create(company=self.company, code="SKU-N", name="شريط", uom="لفة")
        receive(self.company, item=item, warehouse=store, qty="2", rate="10", posting_date=D,
                voucher_type="Opening", voucher_id="OP-1")
        item.reorder_level = Decimal("5")
        item.save(update_fields=["reorder_level"])
        check_reorder_levels(self.company)
        note = Notification.objects.get(company=self.company, kind="reorder")
        self.assertIn("شريط", note.title)
        self.assertEqual(note.url, "/reports/reorder/")


class NotificationPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        self.company, self.chart = make_company()
        self.user = make_user("nt-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        enable_apps(self.company, 'purchasing')
        self.client.post(f"/company/switch/{self.company.id}/")

    def test_bell_shows_the_unread_count_on_any_page(self):
        notify(self.company, kind="invoice", title="اعتُمدت الفاتورة INV-9", url="/invoices/9/")
        page = self.client.get("/")
        self.assertContains(page, "/notifications/")
        self.assertEqual(page.context["unread_notifications"], 1)

    def test_notifications_page_lists_the_link_and_marks_read(self):
        notify(self.company, kind="invoice", title="اعتُمدت الفاتورة INV-9", url="/invoices/9/")
        page = self.client.get("/notifications/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "اعتُمدت الفاتورة INV-9")
        self.assertContains(page, "/invoices/9/")
        self.client.post("/notifications/")
        self.assertEqual(unread_count(self.company), 0)

    def test_posting_an_invoice_from_the_page_creates_a_linked_notification(self):
        from apps.parties.models import Party

        customer = Party.objects.create(company=self.company, name="عميل التنبيهات",
                                       kind="customer", credit_limit=Decimal("0"))
        invoice = create_invoice(self.company, customer_name="عميل التنبيهات",
                                 posting_date=D, kind="sales", party=customer,
                                 lines=[{"description": "خدمة", "quantity": 1,
                                         "unit_price": 500}])
        self.client.post(f"/invoices/{invoice.id}/post/")
        note = Notification.objects.filter(company=self.company, kind="invoice").first()
        self.assertIsNotNone(note)
        self.assertEqual(note.url, f"/invoices/{invoice.id}/")
        self.assertContains(self.client.get("/notifications/"), f"/invoices/{invoice.id}/")

    def test_posting_a_receipt_creates_a_linked_notification(self):
        store = Warehouse.objects.create(company=self.company, name="المخزن", is_default=True)
        item = Item.objects.create(company=self.company, code="SKU-N2", name="صنف التنبيه")
        receipt = create_receipt(self.company, receipt_date=D, supplier_name="مورد",
                                 lines=[{"item": item, "warehouse": store, "qty": "2",
                                         "rate": "50"}])
        self.client.post(f"/stock-receipts/{receipt.id}/post/")
        note = Notification.objects.filter(company=self.company, kind="receipt").first()
        self.assertIsNotNone(note)
        self.assertEqual(note.url, f"/stock-receipts/{receipt.id}/")

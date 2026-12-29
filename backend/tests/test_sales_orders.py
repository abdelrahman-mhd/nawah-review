"""طلبات العملاء: ٣ بنود تتحول لفاتورة بنفسها، ويُمنع التجاوز (الخطة §٢٫٩)."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.models import SalesOrder
from apps.ledger.sales_orders import confirm_order, convert_to_invoice, create_order
from apps.ledger.services import PostingError
from apps.parties.models import Party

from .factories import make_company

LINES = [
    {"description": "بند أ", "quantity": 2, "unit_price": 500},
    {"description": "بند ب", "quantity": 1, "unit_price": 300},
    {"description": "بند ج", "quantity": 5, "unit_price": 100},
]


class SalesOrderTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.customer = Party.objects.create(company=self.company, name="عميل الطلبات",
                                             kind="customer", credit_limit=Decimal("0"))

    def _order(self, lines=None):
        return create_order(self.company, customer_name="عميل الطلبات", order_date=date(2026, 1, 15),
                            lines=lines or LINES, party=self.customer)

    # ١) الطلب يُنشأ برقم وثلاثة بنود ومجموع صحيح
    def test_create_order_with_three_lines(self):
        order = self._order()
        self.assertTrue(order.doc_number.startswith("SO-"))
        self.assertEqual(order.lines.count(), 3)
        self.assertEqual(order.total, Decimal("1800.0000"))
        self.assertEqual(order.status, "draft")

    # ٢) معيار الإنجاز: التحويل لفاتورة بنفس البنود
    def test_convert_to_invoice_keeps_lines(self):
        order = self._order()
        confirm_order(order)
        invoice = convert_to_invoice(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "converted")
        self.assertEqual(order.invoice_id, invoice.id)
        self.assertEqual(invoice.lines.count(), 3)
        self.assertEqual([line.quantity for line in invoice.lines.order_by("line_no")],
                         [Decimal("2.0000"), Decimal("1.0000"), Decimal("5.0000")])
        self.assertEqual(invoice.net_total, Decimal("1800.00"))

    # ٣) يُمنع التحويل مرتين
    def test_convert_twice_is_refused(self):
        order = self._order()
        convert_to_invoice(order)
        with self.assertRaises(PostingError) as caught:
            convert_to_invoice(order)
        self.assertEqual(caught.exception.code, "ORDER_ALREADY_CONVERTED")

    # ٤) يُمنع تجاوز الكمية: سطر مفوتر بالكامل لا يُفوتر ثانيًا
    def test_over_invoicing_is_blocked(self):
        order = self._order()
        convert_to_invoice(order)
        line = order.lines.first()
        line.invoiced_qty = line.quantity
        line.save(update_fields=["invoiced_qty"])
        order.status = "confirmed"
        order.save(update_fields=["status"])
        with self.assertRaises(PostingError) as caught:
            convert_to_invoice(order)
        self.assertEqual(caught.exception.code, "ORDER_LINE_ALREADY_INVOICED")

    # ٥) طلب بلا بنود مرفوض، وكمية صفر مرفوضة
    def test_empty_and_zero_quantity_are_refused(self):
        with self.assertRaises(PostingError):
            create_order(self.company, customer_name="عميل", order_date=date(2026, 1, 16), lines=[])
        with self.assertRaises(PostingError):
            create_order(self.company, customer_name="عميل", order_date=date(2026, 1, 16),
                         lines=[{"description": "صفر", "quantity": 0, "unit_price": 100}])

    # ٦) تأكيد طلب محوَّل مرفوض
    def test_confirm_after_conversion_is_refused(self):
        order = self._order()
        convert_to_invoice(order)
        with self.assertRaises(PostingError):
            confirm_order(order)


class SalesOrderPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        self.company, self.chart = make_company()
        self.user = make_user("so-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    # ٧) إنشاء طلب من الصفحة بثلاثة بنود ثم التحويل لفاتورة
    def test_create_from_page_then_convert(self):
        response = self.client.post("/sales-orders/", {
            "customer_name": "عميل الصفحة", "order_date_text": "15/01/2026",
            "description[]": ["بند أ", "بند ب", "بند ج"],
            "quantity[]": ["2", "1", "5"],
            "unit_price[]": ["500", "300", "100"],
        })
        self.assertEqual(response.status_code, 302)
        order = SalesOrder.objects.get(company=self.company)
        self.assertEqual(order.lines.count(), 3)
        self.assertEqual(order.total, Decimal("1800.0000"))

        detail = self.client.get(f"/sales-orders/{order.id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "تحويل لفاتورة")

        converted = self.client.post(f"/sales-orders/{order.id}/convert/")
        self.assertEqual(converted.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "converted")
        self.assertIsNotNone(order.invoice_id)

    # ٨) الصفحة تُصيَّر والموبايل يستخدم كروت
    def test_pages_render(self):
        listing = self.client.get("/sales-orders/")
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "mob-cards")

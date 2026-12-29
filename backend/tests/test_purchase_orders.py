"""طلبات الشراء: اعتماد بعتبة قبل الإرسال للمورد (الخطة §٢٫٩)."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import ApprovalPolicy, ApprovalRequest
from apps.ledger.models import PurchaseOrder
from apps.ledger.purchase_orders import create_purchase_order, send_to_supplier
from apps.ledger.services import PostingError

from .factories import make_company, make_user, enable_apps

LINES = [
    {"description": "كرتونة A4", "quantity": 10, "unit_price": 250},
    {"description": "حبر طابعة", "quantity": 2, "unit_price": 800},
]


class PurchaseOrderTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.buyer = make_user("po-buyer@example.com", "TestPass123!")
        self.boss = make_user("po-boss@example.com", "TestPass123!")
        ApprovalPolicy.objects.create(company=self.company, document_type="PurchaseOrder",
                                      operation="send", threshold=Decimal("3000"), is_active=True)

    def _order(self, price=250):
        return create_purchase_order(self.company, supplier_name="مورد الورق",
                                     order_date=date(2026, 1, 20),
                                     lines=[{"description": "بند", "quantity": 10, "unit_price": price}],
                                     actor=self.buyer)

    # ١) الطلب يُنشأ مسودة برقم وبنود ومجموع
    def test_create_order(self):
        order = create_purchase_order(self.company, supplier_name="مورد الورق",
                                      order_date=date(2026, 1, 20), lines=LINES, actor=self.buyer)
        self.assertTrue(order.doc_number.startswith("PO-"))
        self.assertEqual(order.lines.count(), 2)
        self.assertEqual(order.total, Decimal("4100.0000"))
        self.assertEqual(order.status, "draft")

    # ٢) معيار الإنجاز: فوق العتبة ينتظر موافقة ولا يُرسل
    def test_above_threshold_waits_for_approval(self):
        order = self._order(price=500)  # 5,000 > 3,000
        with self.assertRaises(PostingError) as caught:
            send_to_supplier(order, actor=self.buyer)
        self.assertEqual(caught.exception.code, "APPROVAL_REQUIRED")
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        request = ApprovalRequest.objects.get(company=self.company, document_id=str(order.id))
        self.assertEqual(request.status, "pending")
        self.assertEqual(request.amount, Decimal("5000.0000"))

    # ٣) بعد الاعتماد يُرسل للمورد
    def test_after_approval_it_is_sent(self):
        from apps.core.approvals import approve

        order = self._order(price=500)
        with self.assertRaises(PostingError):
            send_to_supplier(order, actor=self.buyer)
        request = ApprovalRequest.objects.get(company=self.company, document_id=str(order.id))
        approve(request, self.boss)
        send_to_supplier(order, actor=self.buyer)
        order.refresh_from_db()
        self.assertEqual(order.status, "approved")

    # ٤) تحت العتبة يمر مباشرة بلا طلب موافقة
    def test_below_threshold_passes_directly(self):
        order = self._order(price=100)  # 1,000 < 3,000
        send_to_supplier(order, actor=self.buyer)
        order.refresh_from_db()
        self.assertEqual(order.status, "approved")
        self.assertFalse(ApprovalRequest.objects.filter(company=self.company).exists())

    # ٥) طلب الموافقة لا يُنشأ مرتين
    def test_single_pending_request(self):
        order = self._order(price=500)
        for _ in range(2):
            with self.assertRaises(PostingError):
                send_to_supplier(order, actor=self.buyer)
        self.assertEqual(ApprovalRequest.objects.filter(company=self.company,
                                                        document_id=str(order.id)).count(), 1)

    # ٦) بلا سياسة موافقة: لا عتبة ولا انتظار
    def test_without_policy_no_approval_needed(self):
        ApprovalPolicy.objects.filter(company=self.company).update(is_active=False)
        order = self._order(price=9000)
        send_to_supplier(order, actor=self.buyer)
        order.refresh_from_db()
        self.assertEqual(order.status, "approved")


class PurchaseOrderPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from apps.core.models import Membership

        self.company, _ = make_company()
        self.buyer = make_user("po-page-buyer@example.com", "TestPass123!")
        Membership.objects.create(user=self.user if hasattr(self, "user") else self.buyer,
                                  company=self.company, role="owner")
        self.client.force_login(self.buyer)
        enable_apps(self.company, 'purchasing')
        self.client.post(f"/company/switch/{self.company.id}/")
        ApprovalPolicy.objects.create(company=self.company, document_type="PurchaseOrder",
                                      operation="send", threshold=Decimal("3000"), is_active=True)

    # ٧) إنشاء من الصفحة ثم محاولة إرسال فوق العتبة: الحالة تبقى بانتظار موافقة
    def test_create_then_send_waits_for_approval(self):
        response = self.client.post("/purchase-orders/", {
            "supplier_name": "مورد الورق", "order_date_text": "20/01/2026",
            "description[]": ["كرتونة"], "quantity[]": ["20"], "unit_price[]": ["250"],
        })
        self.assertEqual(response.status_code, 302)
        order = PurchaseOrder.objects.get(company=self.company)
        self.assertEqual(order.total, Decimal("5000.0000"))

        detail = self.client.get(f"/purchase-orders/{order.id}/")
        self.assertEqual(detail.status_code, 200)

        sent = self.client.post(f"/purchase-orders/{order.id}/send/", follow=True)
        self.assertEqual(sent.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.assertContains(sent, "حد الموافقة")

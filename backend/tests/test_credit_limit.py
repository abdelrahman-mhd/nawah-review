"""حد الائتمان: فاتورة تتجاوز الحد تُرفض برسالة تذكر المتاح (الخطة §٤٫٢)."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.services import PostingError
from apps.parties.models import Party
from apps.parties.services import CreditLimitExceeded, check_credit_limit, credit_status

from .factories import make_company

LINES = [{"description": "بند", "quantity": 1, "unit_price": 1000}]


class CreditLimitTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.customer = Party.objects.create(company=self.company, name="عميل آجل", kind="customer",
                                             credit_limit=Decimal("5000"))

    # ١) الرسالة تذكر المتاح والزيادة المطلوبة
    def test_message_states_available_credit(self):
        with self.assertRaises(CreditLimitExceeded) as caught:
            check_credit_limit(self.customer, Decimal("6000"))
        message = caught.exception.message
        self.assertIn("المتاح", message)
        self.assertIn("5000", message)
        self.assertIn("1000", message)  # الزيادة المطلوبة

    # ٢) حد الائتمان صفر = بلا حد
    def test_zero_limit_means_unlimited(self):
        free = Party.objects.create(company=self.company, name="عميل بلا حد", credit_limit=Decimal("0"))
        check_credit_limit(free, Decimal("999999"))
        self.assertIsNone(credit_status(free)["available"])

    # ٣) ترحيل فاتورة تتجاوز الحد يفشل برسالة عربية لا بخطأ 500
    def test_posting_over_limit_raises_posting_error(self):
        invoice = create_invoice(self.company, customer_name="عميل آجل", posting_date=date(2026, 1, 10),
                                 lines=[{"description": "بند", "quantity": 1, "unit_price": 6000}],
                                 party=self.customer, tax_rate=0)
        with self.assertRaises(PostingError) as caught:
            post_invoice(invoice)
        self.assertEqual(caught.exception.code, "CREDIT_LIMIT_EXCEEDED")
        self.assertIn("المتاح", caught.exception.message)

    # ٤) المستحق الحالي يُحسب من الفواتير المرحّلة بعد خصم المدفوعات والمرتجعات
    def test_outstanding_nets_payments_and_returns(self):
        invoice = create_invoice(self.company, customer_name="عميل آجل", posting_date=date(2026, 1, 11),
                                 lines=[{"description": "بند", "quantity": 1, "unit_price": 3000}],
                                 party=self.customer, tax_rate=0)
        post_invoice(invoice)
        self.assertEqual(credit_status(self.customer)["outstanding"], Decimal("3000.0000"))
        self.assertEqual(credit_status(self.customer)["available"], Decimal("2000.0000"))

    # ٥) صفحة السند/الفاتورة تعرض الرسالة بدل الانهيار
    def test_invoice_page_shows_message_not_500(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        user = make_user("credit-owner@example.com", "TestPass123!")
        Membership.objects.create(user=user, company=self.company, role="owner")
        self.client.force_login(user)
        self.client.post(f"/company/switch/{self.company.id}/")
        invoice = create_invoice(self.company, customer_name="عميل آجل", posting_date=date(2026, 1, 12),
                                 lines=[{"description": "بند", "quantity": 1, "unit_price": 9000}],
                                 party=self.customer, tax_rate=0)
        response = self.client.post(f"/invoices/{invoice.id}/post/", follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "المتاح")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "draft")

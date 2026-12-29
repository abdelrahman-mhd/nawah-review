"""طرق الدفع: كيان له حساب مقابل، والسند يستخدمه ويظهر في القائمة (الخطة §٢٫٩)."""
from datetime import date
from decimal import Decimal

from django.db.models import ProtectedError
from django.test import TransactionTestCase

from apps.ledger.models import Payment, PaymentMethod
from apps.ledger.payments import post_payment
from apps.ledger.services import PostingError

from .factories import make_company


class PaymentMethodTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = self.chart["110101"]
        self.bank = self.chart["110201"]
        self.instapay = PaymentMethod.objects.create(
            company=self.company, name="إنستاباي — حساب التشغيل", kind="instapay", account=self.bank)

    # ١) السند بطريقة «إنستاباي» يُرحَّل على حساب الطريقة ويحفظها
    def test_receipt_uses_method_account(self):
        payment = post_payment(self.company, posting_date=date(2026, 1, 10), amount=Decimal("500"),
                               method=self.instapay)
        self.assertEqual(payment.method_id, self.instapay.id)
        debit = payment.posting.entries.get(debit__gt=0)
        self.assertEqual(debit.account_id, self.bank.id)
        self.assertEqual(debit.debit, Decimal("500.0000"))

    # ٢) بلا طريقة: السلوك القديم (بنك ثم نقدية)
    def test_without_method_keeps_default_account(self):
        payment = post_payment(self.company, posting_date=date(2026, 1, 11), amount=Decimal("300"))
        self.assertIsNone(payment.method_id)
        debit = payment.posting.entries.get(debit__gt=0)
        self.assertEqual(debit.account_id, self.bank.id)

    # ٣) طريقة من شركة أخرى تُرفض
    def test_method_from_other_company_is_rejected(self):
        other, _ = make_company(name="شركة أخرى")
        foreign = PaymentMethod.objects.create(company=other, name="بنك تاني", kind="bank",
                                               account=other.accounts.get(code="110201"))
        with self.assertRaises(PostingError):
            post_payment(self.company, posting_date=date(2026, 1, 12), amount=Decimal("100"),
                         method=foreign)

    # ٤) طريقة مستخدمة في سند لا تُحذف
    def test_method_used_by_payment_cannot_be_deleted(self):
        post_payment(self.company, posting_date=date(2026, 1, 13), amount=Decimal("100"),
                     method=self.instapay)
        with self.assertRaises(ProtectedError):
            self.instapay.delete()

    # ٥) الصفحة تُصيَّر، والإنشاء منها يشترط حسابًا
    def test_settings_page_and_validation(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        user = make_user("pay-owner@example.com", "TestPass123!")
        Membership.objects.create(user=user, company=self.company, role="owner")
        self.client.force_login(user)
        self.client.post(f"/company/switch/{self.company.id}/")

        page = self.client.get("/settings/payment-methods/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "إنستاباي")

        # بلا حساب: مرفوض
        self.client.post("/settings/payment-methods/", {"action": "create", "name": "محفظة",
                                                        "kind": "wallet", "account": ""})
        self.assertFalse(PaymentMethod.objects.filter(company=self.company, name="محفظة").exists())

        # بحساب: مقبول
        self.client.post("/settings/payment-methods/", {"action": "create", "name": "محفظة",
                                                        "kind": "wallet", "account": self.cash.id})
        method = PaymentMethod.objects.get(company=self.company, name="محفظة")
        self.assertEqual(method.account_id, self.cash.id)

    # ٦) السند من الصفحة يظهر بطريقته في القائمة
    def test_payment_list_shows_method(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        user = make_user("pay-owner2@example.com", "TestPass123!")
        Membership.objects.create(user=user, company=self.company, role="owner")
        self.client.force_login(user)
        self.client.post(f"/company/switch/{self.company.id}/")
        self.client.post("/payments/new/", {
            "posting_date_text": "10/01/2026", "amount": "750", "kind": "receipt",
            "party_name": "عميل نقدي", "method": self.instapay.id,
        })
        payment = Payment.objects.filter(company=self.company).order_by("-id").first()
        self.assertEqual(payment.method_id, self.instapay.id)
        listing = self.client.get("/payments/")
        self.assertContains(listing, "إنستاباي")

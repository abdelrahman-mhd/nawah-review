"""السندات: إلغاء سند بقيد عكسي، فك التخصيص، وإرجاع حالة الفاتورة، وفلتر التاريخ."""
from datetime import date

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.ledger.allocation import allocate, invoice_remaining
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Payment, PaymentAllocation
from apps.ledger.payment_actions import PaymentError, cancel_payment
from apps.ledger.payments import post_payment

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class PaymentCancelTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة السندات")
        self.owner = make_user("pay-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    def _receipt(self, amount="100", party="عميل"):
        return post_payment(self.company, posting_date=TODAY, amount=amount,
                            kind="receipt", party_name=party, actor=self.owner)

    def _invoice(self, price="100"):
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=TODAY,
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": price}])
        post_invoice(invoice, actor=self.owner)
        invoice.refresh_from_db()
        return invoice

    # ---------- الإلغاء ----------

    def test_cancelling_a_receipt_reverses_it_and_keeps_the_record(self):
        payment = self._receipt()
        self.client.post(reverse("payment_cancel", args=[payment.id]), follow=True)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "cancelled")
        self.assertTrue(Payment.objects.filter(pk=payment.pk).exists())

    def test_a_cancelled_receipt_cannot_be_cancelled_twice(self):
        payment = self._receipt()
        cancel_payment(payment, actor=self.owner)
        payment.refresh_from_db()
        with self.assertRaises(PaymentError):
            cancel_payment(payment, actor=self.owner)

    def test_cancelling_releases_the_allocation_and_reopens_the_invoice(self):
        invoice = self._invoice(price="100")
        payment = self._receipt(amount="114")
        allocate(payment, [(invoice, "114")])
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "paid")

        cancel_payment(payment, actor=self.owner)

        self.assertEqual(PaymentAllocation.objects.filter(payment=payment).count(), 0)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(invoice_remaining(invoice), invoice.grand_total)

    def test_a_receipt_without_invoice_cancels_cleanly(self):
        payment = self._receipt(amount="50")
        cancel_payment(payment, actor=self.owner)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "cancelled")

    def test_a_user_without_payment_permission_cannot_cancel(self):
        payment = self._receipt()
        viewer = make_user("pay-viewer@example.com")
        Membership.objects.create(user=viewer, company=self.company, role="auditor")
        self.client.force_login(viewer)
        self.client.post(reverse("payment_cancel", args=[payment.id]), follow=True)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "posted")

    # ---------- القائمة ----------

    def test_the_list_shows_the_cancel_button_for_posted_receipts(self):
        payment = self._receipt()
        page = self.client.get(reverse("payment_list"))
        self.assertContains(page, reverse("payment_cancel", args=[payment.id]))

    def test_a_cancelled_receipt_has_no_cancel_button(self):
        payment = self._receipt()
        cancel_payment(payment, actor=self.owner)
        page = self.client.get(reverse("payment_list"))
        self.assertNotContains(page, reverse("payment_cancel", args=[payment.id]))

    def test_the_date_filter_limits_the_list(self):
        old = post_payment(self.company, posting_date=date(2026, 10, 1), amount="10",
                           kind="receipt", party_name="قديم", actor=self.owner)
        new = self._receipt(party="حديث")
        page = self.client.get(reverse("payment_list"),
                               {"from_text": "29/12/2026", "to_text": "29/12/2026"})
        ids = [p.id for p in page.context["payments"]]
        self.assertIn(new.id, ids)
        self.assertNotIn(old.id, ids)

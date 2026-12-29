"""الفواتير: تعديل المسودة، حذفها، نسخة جديدة، وفلتر التاريخ."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Invoice

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class InvoiceDraftTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الفواتير")
        self.owner = make_user("inv-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    def _invoice(self, price="100", customer="عميل أ"):
        return create_invoice(self.company, customer_name=customer, posting_date=TODAY,
                              lines=[{"description": "بند", "quantity": "1", "unit_price": price}])

    def _payload(self, price="250", customer="عميل بعد التعديل"):
        return {
            "posting_date_text": "29/12/2026",
            "kind": "sales",
            "customer_name": customer,
            "description[]": ["بند أول", "بند تاني"],
            "quantity[]": ["1", "2"],
            "unit_price[]": [price, "50"],
        }

    # ---------- التعديل ----------

    def test_the_edit_screen_opens_prefilled(self):
        invoice = self._invoice()
        page = self.client.get(reverse("invoice_edit", args=[invoice.id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "عميل أ")
        self.assertContains(page, "بند")

    def test_editing_a_draft_recomputes_the_totals(self):
        invoice = self._invoice()
        self.client.post(reverse("invoice_edit", args=[invoice.id]), self._payload())
        invoice.refresh_from_db()
        self.assertEqual(invoice.customer_name, "عميل بعد التعديل")
        self.assertEqual(invoice.lines.count(), 2)
        # 250 + (2 × 50) = 350 صافي، والضريبة 14% عليها.
        self.assertEqual(Decimal(invoice.net_total), Decimal("350.00"))
        self.assertEqual(Decimal(invoice.grand_total), Decimal("399.00"))

    def test_editing_does_not_create_a_second_invoice(self):
        invoice = self._invoice()
        before = Invoice.objects.filter(company=self.company).count()
        self.client.post(reverse("invoice_edit", args=[invoice.id]), self._payload())
        self.assertEqual(Invoice.objects.filter(company=self.company).count(), before)

    def test_an_empty_edit_is_refused_and_the_old_lines_stay(self):
        invoice = self._invoice()
        payload = self._payload()
        payload["description[]"] = [""]
        payload["quantity[]"] = ["0"]
        payload["unit_price[]"] = ["0"]
        response = self.client.post(reverse("invoice_edit", args=[invoice.id]), payload, follow=True)
        self.assertContains(response, "بلا سطور")
        invoice.refresh_from_db()
        self.assertEqual(invoice.lines.count(), 1)

    def test_a_posted_invoice_cannot_be_edited(self):
        invoice = self._invoice()
        post_invoice(invoice, actor=self.owner)
        response = self.client.get(reverse("invoice_edit", args=[invoice.id]), follow=True)
        self.assertContains(response, "معتمدة، مينفعش تتعدّل")

    # ---------- الحذف ----------

    def test_deleting_a_draft_removes_it_with_its_lines(self):
        invoice = self._invoice()
        self.client.post(reverse("invoice_delete", args=[invoice.id]))
        self.assertFalse(Invoice.objects.filter(pk=invoice.pk).exists())

    def test_a_posted_invoice_cannot_be_deleted(self):
        invoice = self._invoice()
        post_invoice(invoice, actor=self.owner)
        response = self.client.post(reverse("invoice_delete", args=[invoice.id]), follow=True)
        self.assertContains(response, "معتمدة، مينفعش تتحذف")
        self.assertTrue(Invoice.objects.filter(pk=invoice.pk).exists())

    # ---------- النسخة ----------

    def test_duplicating_creates_a_new_draft_with_the_same_lines(self):
        invoice = self._invoice(price="120")
        self.client.post(reverse("invoice_duplicate", args=[invoice.id]))
        copies = Invoice.objects.filter(company=self.company).exclude(pk=invoice.pk)
        self.assertEqual(copies.count(), 1)
        copy = copies.first()
        self.assertEqual(copy.status, "draft")
        self.assertEqual(copy.grand_total, invoice.grand_total)
        self.assertEqual(copy.lines.count(), invoice.lines.count())

    def test_a_posted_invoice_can_be_copied(self):
        invoice = self._invoice()
        post_invoice(invoice, actor=self.owner)
        self.client.post(reverse("invoice_duplicate", args=[invoice.id]))
        self.assertEqual(Invoice.objects.filter(company=self.company, status="draft").count(), 1)

    # ---------- فلتر التاريخ ----------

    def test_the_date_filter_limits_the_list(self):
        old = create_invoice(self.company, customer_name="قديمة",
                             posting_date=TODAY - timedelta(days=60),
                             lines=[{"description": "بند", "quantity": "1", "unit_price": "10"}])
        new = create_invoice(self.company, customer_name="حديثة", posting_date=TODAY,
                             lines=[{"description": "بند", "quantity": "1", "unit_price": "20"}])
        page = self.client.get(reverse("invoice_list"),
                               {"from_text": TODAY.strftime("%d/%m/%Y"),
                                "to_text": TODAY.strftime("%d/%m/%Y")})
        ids = [inv.id for inv in page.context["invoices"]]
        self.assertIn(new.id, ids)
        self.assertNotIn(old.id, ids)

    def test_an_invalid_date_is_ignored_not_crashing(self):
        self._invoice()
        page = self.client.get(reverse("invoice_list"), {"from_text": "مش تاريخ"})
        self.assertEqual(page.status_code, 200)

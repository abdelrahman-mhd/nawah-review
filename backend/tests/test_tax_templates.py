"""قوالب الضريبة: النسبة المحفوظة تُنسخ للفاتورة ولا تغيّر القديم (الخطة §٢٫٩)."""
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice
from apps.ledger.models import Invoice, TaxTemplate
from apps.tax.services import VAT_STANDARD_RATE

from .factories import make_company

LINES = [{"description": "بند", "quantity": 1, "unit_price": 1000}]


class TaxTemplateTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.tax_account = self.chart["210301"]

    # ١) النسبة بين ٠ و١٠٠ فقط
    def test_rate_bounds(self):
        for bad in ("-1", "100.5"):
            with self.assertRaises(IntegrityError):
                with transaction.atomic():
                    TaxTemplate.objects.create(company=self.company, name=f"سيئ {bad}",
                                               rate=Decimal(bad), account=self.tax_account)
        ok = TaxTemplate.objects.create(company=self.company, name="معفاة", rate=Decimal("0"))
        self.assertEqual(ok.rate, Decimal("0.0000"))

    # ٢) القالب الافتراضي هو ما تستخدمه الفاتورة الجديدة
    def test_default_template_rate_is_used(self):
        TaxTemplate.objects.create(company=self.company, name="قياسية", rate=Decimal("14"),
                                   account=self.tax_account, is_default=True)
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 1, 10),
                                 lines=LINES)
        self.assertEqual(invoice.tax_rate, Decimal("0.1400"))
        self.assertEqual(invoice.vat_total, Decimal("140.00"))
        self.assertIsNotNone(invoice.tax_template_id)

    # ٣) تغيير نسبة القالب يسري على الجديد فقط — الفاتورة القديمة محفوظة
    def test_changing_template_does_not_touch_old_invoices(self):
        template = TaxTemplate.objects.create(company=self.company, name="قياسية", rate=Decimal("14"),
                                              account=self.tax_account, is_default=True)
        old = create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 1, 10), lines=LINES)
        template.rate = Decimal("10")
        template.save(update_fields=["rate"])
        new = create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 1, 11), lines=LINES)

        old.refresh_from_db()
        self.assertEqual(old.tax_rate, Decimal("0.1400"))
        self.assertEqual(old.vat_total, Decimal("140.00"))
        self.assertEqual(new.tax_rate, Decimal("0.1000"))
        self.assertEqual(new.vat_total, Decimal("100.00"))

    # ٤) نسبة صريحة تتغلب على القالب
    def test_explicit_rate_wins(self):
        TaxTemplate.objects.create(company=self.company, name="قياسية", rate=Decimal("14"),
                                   account=self.tax_account, is_default=True)
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 1, 12),
                                 lines=LINES, tax_rate=Decimal("0.05"))
        self.assertEqual(invoice.tax_rate, Decimal("0.0500"))

    # ٥) بلا أي قالب: النسبة القياسية 14% كما كانت
    def test_falls_back_to_standard_rate(self):
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 1, 13), lines=LINES)
        self.assertEqual(invoice.tax_rate, VAT_STANDARD_RATE)
        self.assertIsNone(invoice.tax_template_id)

    # ٦) القالب المستخدم في فاتورة لا يُحذف
    def test_template_used_by_invoice_cannot_be_deleted(self):
        from django.db.models import ProtectedError

        template = TaxTemplate.objects.create(company=self.company, name="قياسية", rate=Decimal("14"),
                                              account=self.tax_account, is_default=True)
        create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 1, 14), lines=LINES)
        with self.assertRaises(ProtectedError):
            template.delete()


class TaxTemplatePageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        self.company, self.chart = make_company()
        self.user = make_user("tax-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    # ٧) الصفحة تُصيَّر، والإنشاء منها يعمل
    def test_create_from_page(self):
        page = self.client.get("/settings/tax-templates/")
        self.assertEqual(page.status_code, 200)
        response = self.client.post("/settings/tax-templates/", {
            "action": "create", "name": "ضريبة القيمة المضافة", "rate": "14",
            "account": self.chart["210301"].id,
        })
        self.assertEqual(response.status_code, 302)
        template = TaxTemplate.objects.get(company=self.company, name="ضريبة القيمة المضافة")
        self.assertTrue(template.is_default)
        self.assertEqual(template.rate, Decimal("14.0000"))

    # ٨) تعيين افتراضي جديد يلغي القديم
    def test_make_default_switches(self):
        first = TaxTemplate.objects.create(company=self.company, name="أ", rate=Decimal("14"), is_default=True)
        second = TaxTemplate.objects.create(company=self.company, name="ب", rate=Decimal("5"))
        self.client.post("/settings/tax-templates/", {"action": "make_default", "id": second.id})
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

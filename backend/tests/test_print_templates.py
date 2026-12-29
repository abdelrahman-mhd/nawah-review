"""قوالب طباعة متعددة وشعار واحد (مهمة ٢٣ موجة ٢).

معيار الإنجاز: «تغيير الشعار يظهر في كل القوالب». الشعار في ``CompanyBrand``،
والقوالب تقرأه وقت الطباعة، فلا نسخة ثانية منه في أي قالب.
"""
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TransactionTestCase, override_settings

from apps.core.models import AccountingPeriod, Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import CompanyBrand, PrintTemplate
from apps.ledger.print_templates import brand_for, print_context, set_default, template_for

from .factories import make_company, make_user

TEMP_MEDIA = {"MEDIA_ROOT": "/tmp/bosla-test-media"}


def _logo(name="logo.png"):
    # ملف صغير صالح كصورة PNG (١×١) بلا مكتبات خارجية
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
           b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
           b"\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
    return SimpleUploadedFile(name, png, content_type="image/png")


@override_settings(**TEMP_MEDIA)
class PrintTemplateTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("print@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        AccountingPeriod.objects.create(company=self.company, name="2026",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    # ١) الهوية تُنشأ مرة واحدة لكل منشأة
    def test_brand_is_created_once(self):
        first = brand_for(self.company)
        second = brand_for(self.company)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(CompanyBrand.objects.filter(company=self.company).count(), 1)

    # ٢) الحرف الأول بديل حين لا شعار
    def test_monogram_fallback(self):
        brand = brand_for(self.company)
        self.assertEqual(brand.monogram, self.company.name_ar[:1])

    # ٣) رفع الشعار من الصفحة يظهر في الفاتورة وعرض السعر وكشف الحساب
    def test_logo_upload_shows_in_all_documents(self):
        invoice = create_invoice(self.company, customer_name="عميل الشعار",
                                 posting_date=date(2026, 1, 5),
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}],
                                 actor=self.user)
        post_invoice(invoice, actor=self.user)

        response = self.client.post("/settings/print/", {
            "action": "brand", "address": "القاهرة", "phone": "01000000000",
            "tax_number": "123-456", "logo": _logo(),
        })
        self.assertEqual(response.status_code, 302)
        brand = CompanyBrand.objects.get(company=self.company)
        self.assertTrue(brand.logo)
        logo_url = brand.logo.url

        for url in (f"/invoices/{invoice.pk}/print/", "/settings/print/"):
            page = self.client.get(url)
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, logo_url)

        # نفس الترويسة في عرض السعر وكشف الحساب: القوالب الثلاثة تشمل الجزء نفسه
        from pathlib import Path

        base = Path(__file__).resolve().parent.parent / "templates" / "ledger"
        for name in ("invoice_print.html", "quote_detail.html", "party_statement.html"):
            self.assertIn('include "ledger/_print_brand.html"', (base / name).read_text(encoding="utf-8"))

    # ٤) حذف الشعار يعيد الحرف الأول في المستندات
    def test_remove_logo_falls_back_to_monogram(self):
        brand = brand_for(self.company)
        brand.logo = _logo()
        brand.save()
        self.client.post("/settings/print/", {"action": "remove_logo"})
        brand.refresh_from_db()
        self.assertFalse(brand.logo)
        invoice = create_invoice(self.company, customer_name="عميل",
                                 posting_date=date(2026, 1, 5),
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "50"}],
                                 actor=self.user)
        page = self.client.get(f"/invoices/{invoice.pk}/print/")
        self.assertContains(page, "brand-mark")

    # ٥) القالب الافتراضي لكل نوع مستند، وواحد فقط
    def test_default_template_per_doc_type(self):
        first = PrintTemplate.objects.create(company=self.company, doc_type="invoice", name="رسمي")
        second = PrintTemplate.objects.create(company=self.company, doc_type="invoice", name="مبسّط")
        set_default(self.company, first)
        set_default(self.company, second)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)
        self.assertEqual(template_for(self.company, "invoice").pk, second.pk)
        self.assertIsNone(template_for(self.company, "statement"))

    # ٦) ملاحظات القالب تظهر في الترويسة، وإخفاء الشعار يعمل
    def test_template_header_note_and_logo_toggle(self):
        brand = brand_for(self.company)
        brand.logo = _logo()
        brand.save()
        PrintTemplate.objects.create(company=self.company, doc_type="invoice", name="بلا شعار",
                                     header_note="عرض خاص", show_logo=False, is_default=True)
        invoice = create_invoice(self.company, customer_name="عميل",
                                 posting_date=date(2026, 1, 5),
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}],
                                 actor=self.user)
        page = self.client.get(f"/invoices/{invoice.pk}/print/")
        self.assertContains(page, "عرض خاص")
        self.assertContains(page, "brand-mark")
        self.assertNotContains(page, brand.logo.url)

    # ٧) إضافة قالب من الصفحة ورفض الاسم المكرر لنفس النوع
    def test_create_template_and_reject_duplicate(self):
        self.client.post("/settings/print/", {
            "action": "template", "doc_type": "quote", "name": "قالب العرض",
            "header_note": "ساري ١٥ يومًا", "show_logo": "1", "is_default": "1",
        })
        self.assertEqual(PrintTemplate.objects.filter(company=self.company, doc_type="quote").count(), 1)
        self.client.post("/settings/print/", {
            "action": "template", "doc_type": "quote", "name": "قالب العرض",
        })
        self.assertEqual(PrintTemplate.objects.filter(company=self.company, doc_type="quote").count(), 1)

    # ٨) تغيير الافتراضي من الصفحة يترك واحدًا فقط
    def test_set_default_from_page(self):
        a = PrintTemplate.objects.create(company=self.company, doc_type="statement", name="أ", is_default=True)
        b = PrintTemplate.objects.create(company=self.company, doc_type="statement", name="ب")
        self.client.post("/settings/print/", {"action": "default", "id": b.pk})
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertFalse(a.is_default)
        self.assertTrue(b.is_default)

    # ٩) حذف القالب من الصفحة
    def test_delete_template(self):
        template = PrintTemplate.objects.create(company=self.company, doc_type="invoice", name="قديم")
        self.client.post("/settings/print/", {"action": "delete", "id": template.pk})
        self.assertFalse(PrintTemplate.objects.filter(pk=template.pk).exists())

    # ١٠) سياق الطباعة يربط الهوية بالقالب الصحيح لكل نوع
    def test_print_context_per_doc_type(self):
        brand_for(self.company)
        PrintTemplate.objects.create(company=self.company, doc_type="quote", name="عرض", is_default=True)
        context = print_context(self.company, "quote")
        self.assertEqual(context["print_template"].doc_type, "quote")
        self.assertEqual(context["brand"].company_id, self.company.id)

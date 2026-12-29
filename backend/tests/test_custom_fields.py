"""حقول مخصصة: تعريف، تحقق، وقيم على الفاتورة."""
from datetime import date

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.custom_fields import CustomFieldError, create_field, set_values, values_for
from apps.core.models import CustomField, Membership
from apps.ledger.invoicing import create_invoice

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class CustomFieldTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الحقول")
        self.owner = make_user("fields@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.invoice = create_invoice(self.company, customer_name="عميل", posting_date=TODAY,
                                      lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])

    def test_define_a_field_and_reject_a_duplicate_key(self):
        field = create_field(self.company, entity="invoice", key="project_code", label_ar="كود المشروع")
        self.assertEqual(field.key, "project_code")
        with self.assertRaises(CustomFieldError):
            create_field(self.company, entity="invoice", key="project_code", label_ar="مكرر")

    def test_choice_field_needs_choices(self):
        with self.assertRaises(CustomFieldError):
            create_field(self.company, entity="invoice", key="stage", label_ar="مرحلة", field_type="choice")

    def test_values_are_validated_by_type(self):
        create_field(self.company, entity="invoice", key="amount_x", label_ar="مبلغ", field_type="number")
        create_field(self.company, entity="invoice", key="due_x", label_ar="تاريخ", field_type="date")
        result = set_values(self.company, "invoice", self.invoice.id,
                            {"amount_x": "ألف", "due_x": "31/12/2026"})
        self.assertEqual(len(result["errors"]), 2)
        self.assertEqual(result["saved"], [])

        ok = set_values(self.company, "invoice", self.invoice.id,
                        {"amount_x": "1,250.5", "due_x": "2026-12-31"})
        self.assertEqual(ok["errors"], [])
        stored = {row["field"].key: row["value"] for row in values_for(self.company, "invoice", self.invoice.id)}
        self.assertEqual(stored["amount_x"], "1250.5")
        self.assertEqual(stored["due_x"], "2026-12-31")

    def test_required_field_is_enforced(self):
        create_field(self.company, entity="invoice", key="contract", label_ar="رقم العقد", required=True)
        result = set_values(self.company, "invoice", self.invoice.id, {"contract": "  "})
        self.assertIn("مطلوب", result["errors"][0])

    def test_clearing_a_value_removes_it(self):
        create_field(self.company, entity="invoice", key="note_x", label_ar="ملاحظة")
        set_values(self.company, "invoice", self.invoice.id, {"note_x": "قيمة"})
        set_values(self.company, "invoice", self.invoice.id, {"note_x": ""})
        stored = {row["field"].key: row["value"] for row in values_for(self.company, "invoice", self.invoice.id)}
        self.assertEqual(stored["note_x"], "")

    def test_inactive_fields_disappear_from_the_document(self):
        field = create_field(self.company, entity="invoice", key="hidden_x", label_ar="مخفي")
        field.is_active = False
        field.save(update_fields=["is_active"])
        keys = [row["field"].key for row in values_for(self.company, "invoice", self.invoice.id)]
        self.assertNotIn("hidden_x", keys)

    def test_screen_creates_a_field_and_lists_it(self):
        response = self.client.post(reverse("custom_field_list"), {
            "action": "create", "entity": "invoice", "key": "branch_code",
            "label_ar": "كود الفرع", "field_type": "text",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(CustomField.objects.filter(company=self.company, key="branch_code").exists())
        page = self.client.get(reverse("custom_field_list"))
        self.assertContains(page, "كود الفرع")

    def test_invoice_page_saves_values_and_shows_them(self):
        create_field(self.company, entity="invoice", key="project_code", label_ar="كود المشروع")
        page = self.client.get(reverse("invoice_detail", args=[self.invoice.id]))
        self.assertContains(page, "كود المشروع")
        response = self.client.post(reverse("invoice_detail", args=[self.invoice.id]),
                                    {"action": "custom", "project_code": "PRJ-7"})
        self.assertEqual(response.status_code, 302)
        stored = {row["field"].key: row["value"] for row in values_for(self.company, "invoice", self.invoice.id)}
        self.assertEqual(stored["project_code"], "PRJ-7")
        page = self.client.get(reverse("invoice_detail", args=[self.invoice.id]))
        self.assertContains(page, "PRJ-7")

    def test_fields_of_another_company_do_not_show(self):
        other, _ = make_company("شركة تانية")
        create_field(other, entity="invoice", key="foreign_x", label_ar="حقل برّه")
        page = self.client.get(reverse("invoice_detail", args=[self.invoice.id]))
        self.assertNotContains(page, "حقل برّه")

    def test_screen_needs_settings_permission(self):
        sales = make_user("fields-sales@example.com")
        Membership.objects.create(user=sales, company=self.company, role="sales")
        self.client.force_login(sales)
        self.assertEqual(self.client.get(reverse("custom_field_list")).status_code, 403)

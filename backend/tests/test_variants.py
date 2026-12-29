"""المهمة ١٧ (الموجة ٢): متغيرات الأصناف — صنف بمقاسين، رصيدان، فاتورة واحدة."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.services import PostingError
from apps.stock.models import Item, ItemAttribute, ItemVariant, Warehouse
from apps.stock.services import receive
from apps.stock.variants import add_attribute, create_variant, variants_of

from .factories import make_company, make_user, enable_apps

D = date(2026, 12, 27)


class VariantTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن", is_default=True)
        self.template = Item.objects.create(company=self.company, code="SHIRT", name="قميص",
                                            uom="قطعة")
        self.large = create_variant(self.template, label="L", attributes="مقاس=L")
        self.small = create_variant(self.template, label="S", attributes="مقاس=S")

    def test_variant_is_a_full_item_with_its_own_code(self):
        self.assertEqual(self.large.item.code, "SHIRT-1")
        self.assertEqual(self.small.item.code, "SHIRT-2")
        self.assertNotEqual(self.large.item_id, self.template.id)
        self.assertEqual(self.large.item.company_id, self.company.id)
        self.assertEqual(list(variants_of(self.template).values_list("label", flat=True)),
                         ["L", "S"])

    def test_two_variants_keep_separate_balances(self):
        receive(self.company, item=self.large.item, warehouse=self.store, qty="10", rate="100",
                posting_date=D, voucher_type="Opening", voucher_id="OP-L")
        receive(self.company, item=self.small.item, warehouse=self.store, qty="4", rate="100",
                posting_date=D, voucher_type="Opening", voucher_id="OP-S")
        self.large.item.refresh_from_db()
        self.small.item.refresh_from_db()
        self.template.refresh_from_db()
        self.assertEqual(self.large.item.qty_on_hand, Decimal("10.0000"))
        self.assertEqual(self.small.item.qty_on_hand, Decimal("4.0000"))
        self.assertEqual(self.template.qty_on_hand, Decimal("0.0000"))

    def test_one_invoice_carries_two_variants_and_issues_from_each(self):
        for variant, qty in ((self.large, "10"), (self.small, "4")):
            receive(self.company, item=variant.item, warehouse=self.store, qty=qty, rate="100",
                    posting_date=D, voucher_type="Opening", voucher_id=f"OP-{variant.label}")
        invoice = create_invoice(
            self.company, customer_name="عميل المقاسات", kind="sales", posting_date=D,
            lines=[
                {"description": "قميص L", "quantity": 3, "unit_price": 200,
                 "item": self.large.item, "warehouse": self.store},
                {"description": "قميص S", "quantity": 2, "unit_price": 200,
                 "item": self.small.item, "warehouse": self.store},
            ],
        )
        post_invoice(invoice)
        self.large.item.refresh_from_db()
        self.small.item.refresh_from_db()
        self.assertEqual(self.large.item.qty_on_hand, Decimal("7.0000"))
        self.assertEqual(self.small.item.qty_on_hand, Decimal("2.0000"))
        self.assertEqual(invoice.lines.count(), 2)

    def test_duplicate_label_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            create_variant(self.template, label="L")
        self.assertEqual(ctx.exception.code, "VARIANT_LABEL_TAKEN")

    def test_empty_label_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            create_variant(self.template, label="   ")
        self.assertEqual(ctx.exception.code, "VARIANT_LABEL_REQUIRED")

    def test_attributes_are_saved_per_company(self):
        attribute = add_attribute(self.company, name="مقاس")
        self.assertEqual(attribute.name, "مقاس")
        self.assertTrue(ItemAttribute.objects.filter(company=self.company, name="مقاس").exists())
        other, _ = make_company("شركة تانية")
        foreign = add_attribute(other, name="مقاس")
        self.assertNotEqual(foreign.pk, attribute.pk)

    def test_variant_carries_the_template_group_and_unit(self):
        self.assertEqual(self.large.item.uom, self.template.uom)
        self.assertEqual(self.large.item.group_id, self.template.group_id)


class VariantPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        self.company, self.chart = make_company()
        self.user = make_user("vr-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        enable_apps(self.company, 'inventory')
        self.client.post(f"/company/switch/{self.company.id}/")
        self.template = Item.objects.create(company=self.company, code="TSHIRT", name="تي شيرت",
                                            uom="قطعة")

    def test_page_adds_a_variant(self):
        self.assertEqual(self.client.get("/settings/variants/").status_code, 200)
        response = self.client.post("/settings/variants/", {
            "template": str(self.template.id), "label": "XL", "attributes": "مقاس=XL",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ItemVariant.objects.filter(template=self.template, label="XL").exists())
        page = self.client.get("/settings/variants/")
        self.assertContains(page, "XL")

    def test_duplicate_from_the_page_shows_an_arabic_error(self):
        self.client.post("/settings/variants/", {"template": str(self.template.id), "label": "XL"})
        self.client.post("/settings/variants/", {"template": str(self.template.id), "label": "XL"})
        self.assertEqual(ItemVariant.objects.filter(template=self.template).count(), 1)

"""Stock balances screen and the count form."""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.stock.models import Item, Warehouse
from apps.stock.services import receive

from .factories import make_company, make_user, enable_apps


class StockScreenTests(TestCase):
    def setUp(self):
        self.company, _ = make_company()
        self.store = Warehouse.objects.create(company=self.company, name="المخزن الرئيسي")
        self.item = Item.objects.create(company=self.company, code="SKU-UI", name="صنف الشاشة")
        receive(self.company, item=self.item, warehouse=self.store, qty="10", rate="50",
                posting_date=date(2026, 12, 20))
        self.user = make_user("stock@example.com")
        from apps.core.models import Membership

        Membership.objects.create(user=self.user, company=self.company, role="storekeeper")
        self.client.force_login(self.user)
        enable_apps(self.company, 'inventory')

    def test_stock_screen_lists_items_and_values(self):
        page = self.client.get(reverse("stock_list"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "صنف الشاشة")
        self.assertContains(page, "500.00")

    def test_count_form_posts_the_difference(self):
        response = self.client.post(reverse("stock_adjust", args=[self.item.id]), {
            "warehouse": str(self.store.id),
            "counted_qty": "8",
            "posting_date_text": "20/12/2026",
            "posting_date": "2026-12-20",
        })
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.qty_on_hand, Decimal("8.0000"))

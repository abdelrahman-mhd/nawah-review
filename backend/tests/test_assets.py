"""المهمة ١٨ (الموجة ٢): الأصول الثابتة والإهلاك الشهري."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership
from apps.ledger.assets import (create_asset, monthly_amount, period_of, post_depreciation,
                                schedule)
from apps.ledger.models import AssetDepreciation, FixedAsset
from apps.ledger.services import PostingError, trial_balance
from apps.ledger.statements import income_statement

from .factories import make_company, make_user

D = date(2026, 1, 1)


def _row(report, code):
    return next((row for row in report["rows"] if row["account__code"] == code), None)


class AssetTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()

    def _asset(self, **kwargs):
        params = {"name": "سيارة نقل", "cost": "120000", "life_months": 12, "start_date": D}
        params.update(kwargs)
        return create_asset(self.company, **params)

    def test_asset_is_created_with_a_code_and_straight_line_amount(self):
        asset = self._asset()
        self.assertEqual(asset.code, "FA-0001")
        self.assertEqual(monthly_amount(asset), Decimal("10000.0000"))
        self.assertEqual(asset.asset_account.code, "120101")
        self.assertEqual(asset.accumulated_account.code, "120102")

    def test_purchase_posting_puts_the_asset_on_the_books(self):
        asset = self._asset()
        report = trial_balance(self.company)
        self.assertEqual(_row(report, "120101")["closing"], Decimal("120000.0000"))
        self.assertEqual(_row(report, "110101")["closing"], Decimal("-120000.0000"))
        self.assertTrue(report["balanced"])

    def test_one_month_depreciation_posts_and_shows_in_the_income_statement(self):
        asset = self._asset()
        entry = post_depreciation(asset, period="2026-01")
        self.assertEqual(entry.amount, Decimal("10000.0000"))
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated, Decimal("10000.0000"))
        self.assertEqual(asset.book_value, Decimal("110000.0000"))

        report = income_statement(self.company, date(2026, 1, 1), date(2026, 1, 31))
        expense_codes = [row["code"] for row in report["opex"]["rows"]]
        self.assertIn(asset.depreciation_account.code, expense_codes)
        depreciation_row = next(row for row in report["opex"]["rows"]
                                if row["code"] == asset.depreciation_account.code)
        self.assertEqual(depreciation_row["amount"], Decimal("10000.0000"))
        self.assertEqual(report["net_profit"], Decimal("-10000.0000"))

    def test_the_same_month_cannot_be_posted_twice(self):
        asset = self._asset()
        post_depreciation(asset, period="2026-01")
        asset.refresh_from_db()
        with self.assertRaises(PostingError) as ctx:
            post_depreciation(asset, period="2026-01")
        self.assertEqual(ctx.exception.code, "DEPRECIATION_ALREADY_POSTED")
        self.assertEqual(AssetDepreciation.objects.filter(asset=asset).count(), 1)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated, Decimal("10000.0000"))

    def test_asset_stops_at_its_depreciable_base(self):
        asset = self._asset(cost="30000", salvage_value="6000", life_months=12)
        self.assertEqual(monthly_amount(asset), Decimal("2000.0000"))
        for month in range(1, 13):
            asset.refresh_from_db()
            post_depreciation(asset, period=f"2026-{month:02d}")
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated, Decimal("24000.0000"))
        self.assertEqual(asset.status, "fully_depreciated")
        with self.assertRaises(PostingError) as ctx:
            post_depreciation(asset, period="2027-01")
        self.assertEqual(ctx.exception.code, "ASSET_NOT_ACTIVE")

    def test_schedule_stops_when_the_asset_is_fully_depreciated(self):
        asset = self._asset(cost="30000", life_months=3)
        rows = schedule(asset, months=6)
        self.assertEqual([row["period"] for row in rows], ["2026-01", "2026-02", "2026-03"])
        self.assertEqual(sum(row["amount"] for row in rows), Decimal("30000.0000"))
        self.assertEqual(rows[-1]["remaining"], Decimal("0.0000"))

    def test_invalid_inputs_are_refused(self):
        with self.assertRaises(PostingError) as ctx:
            self._asset(salvage_value="120000")
        self.assertEqual(ctx.exception.code, "INVALID_SALVAGE")
        with self.assertRaises(PostingError) as ctx:
            self._asset(life_months=0)
        self.assertEqual(ctx.exception.code, "INVALID_LIFE")
        with self.assertRaises(PostingError) as ctx:
            self._asset(cost="0")
        self.assertEqual(ctx.exception.code, "INVALID_AMOUNT")
        with self.assertRaises(PostingError) as ctx:
            self._asset(name="  ")
        self.assertEqual(ctx.exception.code, "ASSET_NAME_REQUIRED")

    def test_period_parsing(self):
        self.assertEqual(period_of("2026-3"), "2026-03")
        self.assertEqual(period_of(date(2026, 12, 5)), "2026-12")
        with self.assertRaises(PostingError) as ctx:
            period_of("2026-13")
        self.assertEqual(ctx.exception.code, "INVALID_PERIOD")


class AssetPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        self.company, self.chart = make_company()
        self.user = make_user("fa-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    def test_page_creates_an_asset_and_posts_one_month(self):
        self.assertEqual(self.client.get("/assets/").status_code, 200)
        self.client.post("/assets/", {"name": "كمبيوتر", "cost": "24000", "salvage_value": "0",
                                      "life_months": "24", "start_date_text": "01/01/2026",
                                      "post_purchase": "1"})
        asset = FixedAsset.objects.get(company=self.company, name="كمبيوتر")
        self.assertEqual(asset.code, "FA-0001")

        response = self.client.post(f"/assets/{asset.id}/depreciate/", {"period": "2026-01"})
        self.assertEqual(response.status_code, 302)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated, Decimal("1000.0000"))

        page = self.client.get("/assets/")
        self.assertContains(page, "كمبيوتر")
        self.assertContains(page, "1,000.00")

    def test_double_posting_from_the_page_keeps_one_entry(self):
        self.client.post("/assets/", {"name": "طابعة", "cost": "12000", "life_months": "12",
                                      "start_date_text": "01/01/2026", "post_purchase": "1"})
        asset = FixedAsset.objects.get(company=self.company, name="طابعة")
        self.client.post(f"/assets/{asset.id}/depreciate/", {"period": "2026-01"})
        self.client.post(f"/assets/{asset.id}/depreciate/", {"period": "2026-01"})
        self.assertEqual(AssetDepreciation.objects.filter(asset=asset).count(), 1)

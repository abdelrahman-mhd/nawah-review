"""الموازنة التقديرية ومقارنتها بالفعلي (الخطة §٢٫٩: بند، موازنة، فعلي، انحراف، نسبة)."""
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TransactionTestCase

from apps.core.models import AccountingPeriod
from apps.ledger.budgets import budget_vs_actual
from apps.ledger.models import Budget, CostCenter
from apps.ledger.services import GLLine, post_voucher

from .factories import make_company


class BudgetTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = self.chart["110101"]
        self.sales = self.chart["4101"]
        self.salary = self.chart["5102"]
        self.rent = self.chart["5103"]
        self.january = AccountingPeriod.objects.create(
            company=self.company, name="2026-01",
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
        )
        self.branch_a = CostCenter.objects.create(company=self.company, name="فرع مدينة نصر")
        self.branch_b = CostCenter.objects.create(company=self.company, name="فرع الدقي")

    def _spend(self, tag, account, amount, center, day=10):
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id=tag,
                     posting_date=date(2026, 1, day),
                     lines=[GLLine(account_id=account.id, debit=amount, cost_center_id=center.id),
                            GLLine(account_id=self.cash.id, credit=amount, cost_center_id=center.id)])

    # ١) المبلغ يجب أن يكون أكبر من صفر
    def test_amount_must_be_positive(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Budget.objects.create(company=self.company, cost_center=self.branch_a,
                                      account=self.salary, period=self.january, amount=Decimal("0"))

    # ٢) مركز التكلفة إلزامي
    def test_cost_center_is_required(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Budget.objects.create(company=self.company, cost_center=None,
                                      account=self.salary, period=self.january, amount=Decimal("100"))

    # ٣) موازنة واحدة لكل (مركز، حساب، فترة)
    def test_one_budget_per_center_account_period(self):
        Budget.objects.create(company=self.company, cost_center=self.branch_a,
                              account=self.salary, period=self.january, amount=Decimal("10000"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Budget.objects.create(company=self.company, cost_center=self.branch_a,
                                      account=self.salary, period=self.january, amount=Decimal("5000"))

    # ٤) الانحراف والنسبة: موازنة 10,000 والفعلي 6,000
    def test_variance_and_percentage(self):
        Budget.objects.create(company=self.company, cost_center=self.branch_a,
                              account=self.salary, period=self.january, amount=Decimal("10000"))
        self._spend("B-1", self.salary, Decimal("6000"), self.branch_a)
        report = budget_vs_actual(self.company, [self.january])
        row = next(r for r in report["rows"] if r["code"] == "5102")
        self.assertEqual(row["budget"], Decimal("10000.0000"))
        self.assertEqual(row["actual"], Decimal("6000.0000"))
        self.assertEqual(row["variance"], Decimal("4000.0000"))
        self.assertEqual(row["variance_pct"], Decimal("60.0000"))
        self.assertFalse(row["over_budget"])

    # ٥) تجاوز الموازنة يُعلَّم
    def test_over_budget_is_flagged(self):
        Budget.objects.create(company=self.company, cost_center=self.branch_a,
                              account=self.salary, period=self.january, amount=Decimal("5000"))
        self._spend("B-2", self.salary, Decimal("6500"), self.branch_a)
        row = next(r for r in budget_vs_actual(self.company, [self.january])["rows"] if r["code"] == "5102")
        self.assertTrue(row["over_budget"])
        self.assertEqual(row["variance"], Decimal("-1500.0000"))

    # ٦) فلتر المركز: كل مركز يحمل موازنته وفعله فقط
    def test_filter_by_cost_center(self):
        Budget.objects.create(company=self.company, cost_center=self.branch_a,
                              account=self.salary, period=self.january, amount=Decimal("10000"))
        Budget.objects.create(company=self.company, cost_center=self.branch_b,
                              account=self.rent, period=self.january, amount=Decimal("2000"))
        self._spend("B-3", self.salary, Decimal("4000"), self.branch_a)
        self._spend("B-4", self.rent, Decimal("1500"), self.branch_b, day=12)

        a = budget_vs_actual(self.company, [self.january], cost_center=self.branch_a)
        b = budget_vs_actual(self.company, [self.january], cost_center=self.branch_b)
        whole = budget_vs_actual(self.company, [self.january])

        self.assertEqual(a["total_budget"], Decimal("10000.0000"))
        self.assertEqual(a["total_actual"], Decimal("4000.0000"))
        self.assertEqual(b["total_budget"], Decimal("2000.0000"))
        self.assertEqual(b["total_actual"], Decimal("1500.0000"))
        self.assertEqual(whole["total_budget"], Decimal("12000.0000"))
        self.assertEqual(whole["total_actual"], Decimal("5500.0000"))

    # ٧) مصروف بلا موازنة يظهر بـ«بلا موازنة» لا يُخفى
    def test_unbudgeted_actual_is_shown(self):
        Budget.objects.create(company=self.company, cost_center=self.branch_a,
                              account=self.salary, period=self.january, amount=Decimal("10000"))
        self._spend("B-5", self.rent, Decimal("900"), self.branch_a)
        report = budget_vs_actual(self.company, [self.january])
        rent = next(r for r in report["rows"] if r["code"] == "5103")
        self.assertTrue(rent["unbudgeted"])
        self.assertEqual(rent["variance"], Decimal("-900.0000"))
        self.assertIsNone(rent["variance_pct"])

    # ٨) حساب الإيراد بعلامته الطبيعية (دائن موجب)
    def test_income_account_sign(self):
        Budget.objects.create(company=self.company, cost_center=self.branch_a,
                              account=self.sales, period=self.january, amount=Decimal("20000"))
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="B-6",
                     posting_date=date(2026, 1, 15),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("12000"), cost_center_id=self.branch_a.id),
                            GLLine(account_id=self.sales.id, credit=Decimal("12000"), cost_center_id=self.branch_a.id)])
        row = next(r for r in budget_vs_actual(self.company, [self.january])["rows"] if r["code"] == "4101")
        self.assertEqual(row["actual"], Decimal("12000.0000"))
        self.assertEqual(row["variance"], Decimal("8000.0000"))
        self.assertEqual(row["variance_pct"], Decimal("60.0000"))


class BudgetPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        self.company, self.chart = make_company()
        self.user = make_user("budget-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.period = AccountingPeriod.objects.create(
            company=self.company, name="2026-01",
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
        )
        self.center = CostCenter.objects.create(company=self.company, name="فرع المعادي")
        Budget.objects.create(company=self.company, cost_center=self.center,
                              account=self.chart["5102"], period=self.period, amount=Decimal("9000"))

    # ٩) صفحتا الموازنات والمقارنة تُصيَّران
    def test_budget_pages_render(self):
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")
        listing = self.client.get("/budgets/")
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "9,000.00")
        report = self.client.get(f"/reports/budget-vs-actual/?period={self.period.id}")
        self.assertEqual(report.status_code, 200)
        self.assertContains(report, "مقارنة الموازنة")

    # ١٠) إضافة بند من الصفحة ثم ظهوره في المقارنة
    def test_create_budget_from_page(self):
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")
        response = self.client.post("/budgets/", {
            "action": "create", "period": self.period.id, "cost_center": self.center.id,
            "account": self.chart["5103"].id, "amount": "2500",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Budget.objects.filter(company=self.company, account=self.chart["5103"]).exists())

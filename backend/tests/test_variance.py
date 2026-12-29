"""تقرير الانحراف: مصروف تجاوز الموازنة يظهر بانحراف واضح (مهمة ١٩ موجة ٢).

الموازنة تُقرأ من ``Budget`` والفعلي من سطور ``GLEntry`` — لا رقم مخزَّن. الكتلة
``variance_block`` ترتّب التجاوزات بالأكبر وتعطي كل بند مبلغ التجاوز ونسبته
وحدّته، والصفحة تعرضها في تنبيه أعلى التقرير قبل أي جدول.
"""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AccountingPeriod, Membership
from apps.ledger.budgets import budget_progress, budget_vs_actual, variance_block
from apps.ledger.models import Budget, CostCenter
from apps.ledger.services import GLLine, post_voucher

from .factories import make_company, make_user


class VarianceBlockTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = self.chart["110101"]
        self.sales = self.chart["4101"]
        self.salary = self.chart["5102"]
        self.rent = self.chart["5103"]
        self.utilities = self.chart["5104"]
        self.january = AccountingPeriod.objects.create(
            company=self.company, name="2026-01",
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
        )
        self.center = CostCenter.objects.create(company=self.company, name="فرع مدينة نصر")

    def _spend(self, tag, account, amount, center=None, day=10):
        center = center or self.center
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id=tag,
                     posting_date=date(2026, 1, day),
                     lines=[GLLine(account_id=account.id, debit=amount, cost_center_id=center.id),
                            GLLine(account_id=self.cash.id, credit=amount, cost_center_id=center.id)])

    def _budget(self, account, amount, center=None, period=None):
        return Budget.objects.create(company=self.company, cost_center=center or self.center,
                                     account=account, period=period or self.january,
                                     amount=Decimal(amount))

    # ١) المصروف المتجاوز يظهر في «المتجاوز» بماله ونسبته، وغيره في «داخل الموازنة»
    def test_over_budget_expense_is_listed_with_amount_and_pct(self):
        self._budget(self.salary, "5000")
        self._spend("V-1", self.salary, Decimal("6500"))
        variance = budget_vs_actual(self.company, [self.january])["variance"]
        self.assertEqual(variance["over_count"], 1)
        row = variance["over"][0]
        self.assertEqual(row["name"], "مصروف الرواتب والأجور")
        self.assertEqual(row["overrun"], Decimal("1500.0000"))
        self.assertEqual(row["overrun_pct"], Decimal("30.0000"))
        self.assertEqual(variance["over_total"], Decimal("1500.0000"))
        self.assertEqual(variance["over_budget_total"], Decimal("5000.0000"))
        self.assertEqual(variance["over_pct"], Decimal("30.0000"))

    # ٢) المصروف داخل الموازنة لا يُعدّ تجاوزًا
    def test_expense_within_budget_is_not_over(self):
        self._budget(self.salary, "5000")
        self._spend("V-2", self.salary, Decimal("4000"))
        variance = budget_vs_actual(self.company, [self.january])["variance"]
        self.assertEqual(variance["over_count"], 0)
        self.assertEqual(variance["over_total"], Decimal("0.0000"))
        self.assertEqual([r["name"] for r in variance["within"]], ["مصروف الرواتب والأجور"])

    # ٣) حدّة التجاوز: ٢٥٪ أو أكثر حاد، وأقل منها تجاوز عادي
    def test_severity_threshold(self):
        self._budget(self.salary, "10000")
        self._spend("V-3", self.salary, Decimal("12500"))
        self._budget(self.rent, "10000")
        self._spend("V-4", self.rent, Decimal("12400"))
        variance = budget_vs_actual(self.company, [self.january])["variance"]
        by_code = {row["code"]: row for row in variance["over"]}
        self.assertEqual(by_code["5102"]["severity"], "sharp")
        self.assertEqual(by_code["5103"]["severity"], "over")
        self.assertEqual(variance["sharp_count"], 1)

    # ٤) الترتيب بالأكبر تجاوزًا أولًا
    def test_over_rows_sorted_by_biggest_overrun(self):
        self._budget(self.salary, "1000")
        self._spend("V-5", self.salary, Decimal("1200"))      # تجاوز 200
        self._budget(self.rent, "1000")
        self._spend("V-6", self.rent, Decimal("4000"))        # تجاوز 3000
        over = budget_vs_actual(self.company, [self.january])["variance"]["over"]
        self.assertEqual([row["code"] for row in over], ["5103", "5102"])
        self.assertEqual(over[0]["overrun"], Decimal("3000.0000"))

    # ٥) الإيراد فوق الموازنة ليس تجاوزًا، ونقصه يظهر في جدوله
    def test_income_is_never_an_overrun_and_shortfall_is_listed(self):
        self._budget(self.sales, "20000")
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="V-7",
                     posting_date=date(2026, 1, 15),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("25000"), cost_center_id=self.center.id),
                            GLLine(account_id=self.sales.id, credit=Decimal("25000"), cost_center_id=self.center.id)])
        variance = budget_vs_actual(self.company, [self.january])["variance"]
        self.assertEqual(variance["over_count"], 0)

        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="V-8",
                     posting_date=date(2026, 1, 20),
                     lines=[GLLine(account_id=self.sales.id, debit=Decimal("10000"), cost_center_id=self.center.id),
                            GLLine(account_id=self.cash.id, credit=Decimal("10000"), cost_center_id=self.center.id)])
        variance = budget_vs_actual(self.company, [self.january])["variance"]
        self.assertEqual(variance["over_count"], 0)
        self.assertEqual(variance["shortfalls"][0]["shortfall"], Decimal("5000.0000"))
        self.assertEqual(variance["shortfalls"][0]["shortfall_pct"], Decimal("25.0000"))

    # ٦) المصروف بلا موازنة يُجمع وحده ولا يُحسب تجاوزًا
    def test_unbudgeted_expense_is_separate(self):
        self._budget(self.salary, "5000")
        self._spend("V-9", self.utilities, Decimal("700"))
        variance = budget_vs_actual(self.company, [self.january])["variance"]
        self.assertEqual(variance["over_count"], 0)
        self.assertEqual(variance["unbudgeted_total"], Decimal("700.0000"))
        self.assertEqual(variance["unbudgeted"][0]["code"], "5104")

    # ٧) الموازنة الموزّعة على الفروع: كل بند يقارن بفعله داخل شجرته فقط
    def test_budget_progress_compares_inside_own_center(self):
        branch = CostCenter.objects.create(company=self.company, name="فرع الدقي")
        self._budget(self.salary, "5000", center=self.center)
        self._budget(self.salary, "5000", center=branch)
        self._spend("V-10", self.salary, Decimal("6000"), center=self.center)
        rows = {row["cost_center"].id: row for row in budget_progress(self.company, [self.january])}
        self.assertEqual(rows[self.center.id]["actual"], Decimal("6000.0000"))
        self.assertTrue(rows[self.center.id]["over_budget"])
        self.assertEqual(rows[branch.id]["actual"], Decimal("0.0000"))
        self.assertFalse(rows[branch.id]["over_budget"])

    # ٨) صرف على مركز فرعي يُحسب على موازنة المركز الأب
    def test_budget_progress_includes_child_center_spend(self):
        child = CostCenter.objects.create(company=self.company, name="فرع مدينة نصر — فرع ٢",
                                          parent=self.center)
        self._budget(self.salary, "5000", center=self.center)
        self._spend("V-11", self.salary, Decimal("5500"), center=child)
        row = budget_progress(self.company, [self.january])[0]
        self.assertEqual(row["actual"], Decimal("5500.0000"))
        self.assertTrue(row["over_budget"])
        self.assertEqual(row["overrun"], Decimal("500.0000"))

    # ٩) كتلة الانحراف تعمل على صفوف خام بلا كراش حين لا موازنات
    def test_variance_block_empty(self):
        variance = variance_block([])
        self.assertEqual(variance["over_count"], 0)
        self.assertIsNone(variance["over_pct"])
        self.assertEqual(variance["over"], [])


class VariancePageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("variance-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.period = AccountingPeriod.objects.create(
            company=self.company, name="2026-01",
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
        )
        self.center = CostCenter.objects.create(company=self.company, name="فرع المعادي")
        self.salary = self.chart["5102"]
        self.rent = self.chart["5103"]
        Budget.objects.create(company=self.company, cost_center=self.center, account=self.salary,
                              period=self.period, amount=Decimal("5000"))
        Budget.objects.create(company=self.company, cost_center=self.center, account=self.rent,
                              period=self.period, amount=Decimal("2000"))
        for tag, account, amount in (("P-1", self.salary, Decimal("6500")),
                                     ("P-2", self.rent, Decimal("1500"))):
            post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id=tag,
                         posting_date=date(2026, 1, 12),
                         lines=[GLLine(account_id=account.id, debit=amount, cost_center_id=self.center.id),
                                GLLine(account_id=self.chart["110101"].id, credit=amount,
                                       cost_center_id=self.center.id)])
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    # ١٠) صفحة تقرير الانحراف تُصيَّر وتُعلن التجاوز في تنبيه أعلى الصفحة
    def test_variance_page_shows_over_budget_alert(self):
        response = self.client.get(f"/reports/variance/?period={self.period.id}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "بنود مصروف تجاوزت الموازنة")
        self.assertContains(response, "1,500.00")          # مبلغ التجاوز
        self.assertContains(response, "مصروف الرواتب والأجور")
        self.assertContains(response, "تجاوز حاد")          # ٣٠٪ فوق الموازنة

    # ١١) «التجاوزات فقط» يخفي البنود داخل الموازنة
    def test_only_over_filter_hides_within_rows(self):
        full = self.client.get(f"/reports/variance/?period={self.period.id}")
        self.assertContains(full, "مصروف الإيجار")
        only = self.client.get(f"/reports/variance/?period={self.period.id}&only=over")
        self.assertEqual(only.status_code, 200)
        self.assertContains(only, "مصروف الرواتب والأجور")
        self.assertNotContains(only, "مصروف داخل الموازنة")

    # ١٢) شاشة الموازنات تعرض الفعلي والانحراف لكل بند وتعلّم المتجاوز
    def test_budget_list_shows_actual_and_flags_overrun(self):
        response = self.client.get("/budgets/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "6,500.00")           # الفعلي
        self.assertContains(response, "بند موازنة تجاوز فعْله داخل مركزه")
        self.assertContains(response, "تجاوز حاد")

    # ١٤) اتجاه الفرق موحّد: «تجاوز» موجب في الشاشتين، و«وفر» لما تحت الموازنة
    def test_gap_direction_is_labelled_on_both_screens(self):
        listing = self.client.get("/budgets/")
        self.assertContains(listing, "تجاوز 1,500.00")     # الرواتب فوق موازنتها
        self.assertContains(listing, "وفر 500.00")         # الإيجار داخل موازنته
        self.assertNotContains(listing, "-1,500.00")

        comparison = self.client.get(f"/reports/budget-vs-actual/?period={self.period.id}")
        self.assertContains(comparison, "تجاوز 1,500.00")
        self.assertContains(comparison, "وفر 500.00")
        self.assertNotContains(comparison, "-1,500.00")

        variance = self.client.get(f"/reports/variance/?period={self.period.id}")
        self.assertContains(variance, "1,500.00")
        self.assertContains(variance, "تجاوز")

    # ١٣) فلتر مركز التكلفة في تقرير الانحراف يعمل
    def test_variance_page_filters_by_cost_center(self):
        other = CostCenter.objects.create(company=self.company, name="فرع طنطا")
        response = self.client.get(f"/reports/variance/?period={self.period.id}&cc={other.id}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "لا مصروف تجاوز موازنته")

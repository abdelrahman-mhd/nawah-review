"""مركز التكلفة: العمود، الافتراضي، الوراثة، وتقارير المركز (الخطة §٢٫٨)."""
from datetime import date
from decimal import Decimal

from django.db.models import ProtectedError
from django.test import TestCase, TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import CostCenter, GLEntry
from apps.ledger.services import GLLine, post_voucher
from apps.ledger.services import trial_balance as build_trial_balance
from apps.ledger.statements import (
    balance_sheet,
    income_statement,
    lines_without_cost_center,
)

from .factories import make_company

JAN_FROM, JAN_TO = date(2026, 1, 1), date(2026, 1, 31)


class CostCenterDefaultTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = self.chart["110101"]
        self.capital = self.chart["3101"]
        self.sales = self.chart["4101"]
        self.cogs = self.chart["5101"]
        self.default = CostCenter.objects.get(company=self.company, name="المركز العام")

    # ١) كل منشأة تُنشأ بمركز افتراضي واحد
    def test_company_is_created_with_one_default_center(self):
        self.assertEqual(CostCenter.objects.filter(company=self.company).count(), 1)
        self.assertEqual(self.company.default_cost_center_id, self.default.id)
        self.assertTrue(self.default.is_active)

    # ٢) سطر بلا مركز يُسجَّل على الافتراضي
    def test_line_without_center_lands_on_default(self):
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="CC-1",
                     posting_date=date(2026, 1, 5),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("1000")),
                            GLLine(account_id=self.capital.id, credit=Decimal("1000"))])
        centers = set(GLEntry.objects.filter(company=self.company).values_list("cost_center_id", flat=True))
        self.assertEqual(centers, {self.default.id})

    # ٣) مركز محدَّد صراحةً لا يُستبدل بالافتراضي
    def test_explicit_center_is_kept(self):
        branch = CostCenter.objects.create(company=self.company, name="فرع المعادي")
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="CC-2",
                     posting_date=date(2026, 1, 6),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("500"), cost_center_id=branch.id),
                            GLLine(account_id=self.capital.id, credit=Decimal("500"), cost_center_id=branch.id)])
        centers = set(GLEntry.objects.filter(company=self.company).values_list("cost_center_id", flat=True))
        self.assertEqual(centers, {branch.id})

    # ٤) مركز له حركة لا يُحذف
    def test_center_with_movement_cannot_be_deleted(self):
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="CC-3",
                     posting_date=date(2026, 1, 7),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("300")),
                            GLLine(account_id=self.capital.id, credit=Decimal("300"))])
        with self.assertRaises(ProtectedError):
            self.default.delete()

    # ٥) منشأة بلا مركز افتراضي: السطر يبقى بلا مركز ويظهر في تقرير المتابعة
    def test_company_without_default_reports_centerless_lines(self):
        company, chart = make_company(name="شركة بلا افتراضي")
        company.default_cost_center = None
        company.save(update_fields=["default_cost_center"])
        post_voucher(company=company, voucher_type="Journal Entry", voucher_id="CC-4",
                     posting_date=date(2026, 1, 8),
                     lines=[GLLine(account_id=chart["110101"].id, debit=Decimal("250")),
                            GLLine(account_id=chart["3101"].id, credit=Decimal("250"))])
        report = lines_without_cost_center(company)
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["total_debit"], Decimal("250.0000"))
        self.assertEqual(report["total_credit"], Decimal("250.0000"))


class CostCenterInvoiceTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.default = CostCenter.objects.get(company=self.company, name="المركز العام")
        self.branch_a = CostCenter.objects.create(company=self.company, name="فرع مدينة نصر")
        self.branch_b = CostCenter.objects.create(company=self.company, name="فرع الدقي")

    def _invoice(self, lines, cost_center=None, tax_rate=0):
        invoice = create_invoice(
            self.company, customer_name="عميل نقدي", posting_date=date(2026, 1, 12),
            lines=lines, tax_rate=tax_rate, cost_center=cost_center,
        )
        post_invoice(invoice)
        invoice.refresh_from_db()
        return invoice

    # ٦) مركز رأس الفاتورة يورَّث لكل سطورها
    def test_header_center_inherits_to_lines(self):
        invoice = self._invoice(
            [{"description": "بند", "quantity": 1, "unit_price": 1000}], cost_center=self.branch_a
        )
        self.assertEqual({line.cost_center_id for line in invoice.lines.all()}, {self.branch_a.id})
        centers = set(GLEntry.objects.filter(company=self.company, posting=invoice.posting)
                      .values_list("cost_center_id", flat=True))
        self.assertEqual(centers, {self.branch_a.id})

    # ٧) فاتورة بسطور في مركزين: الإيراد يُقسَّم، والمجموع لا يتغير
    def test_invoice_with_two_centers_splits_revenue(self):
        invoice = self._invoice([
            {"description": "بند أ", "quantity": 1, "unit_price": 200, "cost_center": self.branch_a},
            {"description": "بند ب", "quantity": 1, "unit_price": 100, "cost_center": self.branch_b},
        ])
        revenue = GLEntry.objects.filter(company=self.company, posting=invoice.posting,
                                         account_id=self.chart["4101"].id)
        by_center = {row.cost_center_id: row.credit for row in revenue}
        self.assertEqual(by_center[self.branch_a.id], Decimal("200.0000"))
        self.assertEqual(by_center[self.branch_b.id], Decimal("100.0000"))
        self.assertEqual(sum(by_center.values()), invoice.net_total)
        # القيد متوازن بعد التقسيم
        self.assertEqual(invoice.posting.total_debit, invoice.posting.total_credit)

    # ٨) قائمة الدخل بمركز: كل مركز يحمل إيراده فقط
    def test_income_statement_filters_by_center(self):
        self._invoice([{"description": "أ", "quantity": 1, "unit_price": 700}], cost_center=self.branch_a)
        self._invoice([{"description": "ب", "quantity": 1, "unit_price": 300}], cost_center=self.branch_b)

        total = income_statement(self.company, JAN_FROM, JAN_TO)
        a = income_statement(self.company, JAN_FROM, JAN_TO, cost_center=self.branch_a)
        b = income_statement(self.company, JAN_FROM, JAN_TO, cost_center=self.branch_b)

        self.assertEqual(total["revenue"]["total"], Decimal("1000.0000"))
        self.assertEqual(a["revenue"]["total"], Decimal("700.0000"))
        self.assertEqual(b["revenue"]["total"], Decimal("300.0000"))
        self.assertEqual(a["revenue"]["total"] + b["revenue"]["total"], total["revenue"]["total"])

    # ٩) مركز أب يشمل أبناءه
    def test_parent_center_includes_children(self):
        child = CostCenter.objects.create(company=self.company, name="قسم التوصيل", parent=self.branch_a)
        self._invoice([{"description": "أ", "quantity": 1, "unit_price": 450}], cost_center=child)
        parent_report = income_statement(self.company, JAN_FROM, JAN_TO, cost_center=self.branch_a)
        child_report = income_statement(self.company, JAN_FROM, JAN_TO, cost_center=child)
        self.assertEqual(parent_report["revenue"]["total"], Decimal("450.0000"))
        self.assertEqual(child_report["revenue"]["total"], Decimal("450.0000"))

    # ١٠) الميزانية بمركز تبقى متوازنة
    def test_balance_sheet_by_center_stays_balanced(self):
        self._invoice([{"description": "أ", "quantity": 1, "unit_price": 900}],
                      cost_center=self.branch_a, tax_rate=Decimal("0.14"))
        report = balance_sheet(self.company, date(2026, 1, 31), cost_center=self.branch_a)
        self.assertTrue(report["balanced"])
        self.assertEqual(report["difference"], Decimal("0.0000"))

    # ١١) ميزان المراجعة بمركز يطابق قائمة الدخل بمركز
    def test_trial_balance_filters_by_center(self):
        self._invoice([{"description": "أ", "quantity": 1, "unit_price": 600}], cost_center=self.branch_a)
        tb = build_trial_balance(self.company, date_from=JAN_FROM, date_to=JAN_TO, cost_center=self.branch_a)
        revenue = sum(row["closing"] for row in tb["rows"] if row["account__code"].startswith("4"))
        report = income_statement(self.company, JAN_FROM, JAN_TO, cost_center=self.branch_a)
        self.assertEqual(report["revenue"]["total"], Decimal(str(-revenue)).quantize(Decimal("0.0001")))


class CostCenterPageTests(TestCase):
    def setUp(self):
        self.company, _ = make_company()
        from tests.factories import make_user
        self.user = make_user("cc-owner@example.com", "TestPass123!")
        from apps.core.models import Membership
        Membership.objects.create(user=self.user, company=self.company, role="owner")

    # ١٢) صفحة الإعدادات وصفحة تقرير «بلا مركز» تُصيَّران
    def test_settings_page_renders(self):
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")
        response = self.client.get("/settings/cost-centers/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "المركز العام")

"""Payroll: Egyptian tax brackets, insurance caps, posting and screens."""
from datetime import date
from decimal import Decimal

from django.test import Client, TransactionTestCase

from apps.core.models import Membership
from apps.ledger.models import GLEntry
from apps.ledger.services import PostingError
from apps.payroll.models import Employee, PayrollRun
from apps.payroll.services import (
    annual_income_tax, compute_payslip, create_run, insurance_base, monthly_income_tax,
    payroll_report, post_run,
)

from .factories import make_company, make_user, enable_apps


class TaxRuleTests(TransactionTestCase):
    reset_sequences = True

    def test_brackets_follow_law_7_2024(self):
        # 40,000 taxable at 0% -> nothing.
        self.assertEqual(annual_income_tax(60000), Decimal("0"))
        # 80,000 taxable: 15,000 at 10% + 15,000 at 15% + 10,000 at 20%.
        self.assertEqual(annual_income_tax(100000), Decimal("5750.0000"))
        # 180,000 taxable: 1,500 + 2,250 + 110,000 at 20%.
        self.assertEqual(annual_income_tax(200000), Decimal("25750.0000"))

    def test_annual_income_is_rounded_down_to_ten_pounds(self):
        self.assertEqual(annual_income_tax(100009), annual_income_tax(100000))

    def test_monthly_withholding_is_a_twelfth_of_the_annual_tax(self):
        self.assertEqual(monthly_income_tax(10000), Decimal("812.50"))
        self.assertEqual(monthly_income_tax(5000), Decimal("0.00"))

    def test_insurance_wage_is_capped(self):
        self.assertEqual(insurance_base(Decimal("1000")), Decimal("2300"))
        self.assertEqual(insurance_base(Decimal("9500")), Decimal("9500"))
        self.assertEqual(insurance_base(Decimal("30000")), Decimal("14500"))


class PayslipAndRunTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.employee = Employee.objects.create(
            company=self.company, code="E-1", full_name="أحمد محمود", job_title="محاسب",
            hire_date=date(2025, 1, 1), basic_salary=Decimal("8000"),
            housing_allowance=Decimal("1000"), transport_allowance=Decimal("500"),
        )

    def test_payslip_math(self):
        slip = compute_payslip(self.employee)
        self.assertEqual(slip["gross"], Decimal("9500.0000"))
        self.assertEqual(slip["insurance_employee"], Decimal("1045.0000"))   # 11% of 9,500
        self.assertEqual(slip["insurance_employer"], Decimal("1781.2500"))   # 18.75%
        self.assertEqual(slip["tax"], Decimal("503.50"))
        self.assertEqual(slip["net"], Decimal("7951.5000"))

    def test_uninsured_employee_pays_no_social_insurance(self):
        self.employee.insured = False
        self.employee.save(update_fields=["insured"])
        slip = compute_payslip(self.employee)
        self.assertEqual(slip["insurance_employee"], Decimal("0"))
        self.assertGreater(slip["tax"], Decimal("503.50"))

    def test_run_posts_a_balanced_payroll_entry(self):
        run = create_run(self.company, date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(run.net_total, Decimal("7951.5000"))
        post_run(run)
        run.refresh_from_db()
        self.assertEqual(run.status, "posted")
        entries = GLEntry.objects.filter(posting=run.posting)
        self.assertEqual(sum(e.debit for e in entries), sum(e.credit for e in entries))
        self.assertEqual(sum(e.debit for e in entries), Decimal("11281.2500"))
        payable = entries.get(account__code="2105")
        self.assertEqual(payable.credit, Decimal("7951.5000"))
        insurance = entries.get(account__code="2104")
        self.assertEqual(insurance.credit, Decimal("2826.2500"))  # 1,045 + 1,781.25
        tax = entries.get(account__code="210302")
        self.assertEqual(tax.credit, Decimal("503.5000"))

    def test_a_posted_run_cannot_be_posted_twice(self):
        run = create_run(self.company, date(2026, 12, 1), date(2026, 12, 31))
        post_run(run)
        with self.assertRaises(PostingError) as caught:
            post_run(run)
        self.assertEqual(caught.exception.code, "ALREADY_POSTED")

    def test_report_totals_only_posted_runs(self):
        run = create_run(self.company, date(2026, 12, 1), date(2026, 12, 31))
        create_run(self.company, date(2027, 1, 1), date(2027, 1, 31))  # stays draft
        post_run(run)
        report = payroll_report(self.company)
        self.assertEqual(len(report["rows"]), 1)
        self.assertEqual(report["totals"]["net_total"], Decimal("7951.5000"))


class PayrollScreenTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.user = make_user("payroll@example.com")
        Membership.objects.create(user=self.user, company=self.company, role="payroll_officer")
        self.client = Client()
        self.client.force_login(self.user)
        enable_apps(self.company, 'hr')

    def test_employee_run_and_report_screens(self):
        added = self.client.post("/employees/", {
            "code": "E-9", "full_name": "سارة علي", "job_title": "محاسبة",
            "hire_date": "01/03/2025", "basic_salary": "6000",
            "housing_allowance": "500", "transport_allowance": "0",
            "other_allowance": "0", "insured": "on",
        })
        self.assertEqual(added.status_code, 302)
        created = self.client.post("/payroll/new/", {
            "name": "رواتب ديسمبر", "period_start": "01/12/2026", "period_end": "31/12/2026",
        })
        self.assertEqual(created.status_code, 302)
        detail = self.client.get(created.url)
        self.assertContains(detail, "سارة علي")
        run = PayrollRun.objects.get()
        posted = self.client.post(f"/payroll/{run.pk}/post/")
        self.assertEqual(posted.status_code, 302)
        report = self.client.get("/reports/payroll/")
        self.assertContains(report, "تقرير الرواتب")
        self.assertContains(report, "رواتب ديسمبر")

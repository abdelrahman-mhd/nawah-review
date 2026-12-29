"""Payroll models: employees, monthly runs, payslips (V3.2 §9).

Provenance: original code. Egyptian tax brackets follow Income Tax Law 91/2005
as amended by Law 7/2024 (Official Gazette, 21 February 2024) and the social
insurance caps published for 2025 — see apps/payroll/services.py.
"""
from django.db import models

from apps.core.models import Company


class Employee(models.Model):
    STATUS = [("active", "على رأس العمل"), ("terminated", "منتهي الخدمة")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="employees")
    code = models.CharField(max_length=30)
    full_name = models.CharField(max_length=150)
    job_title = models.CharField(max_length=100, blank=True, default="")
    hire_date = models.DateField()
    basic_salary = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    housing_allowance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    transport_allowance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    other_allowance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    insured = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=STATUS, default="active")
    notes = models.TextField(blank=True, default="")

    class Meta:
        unique_together = [("company", "code")]
        verbose_name = "موظف"
        verbose_name_plural = "الموظفون"
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.full_name}"

    @property
    def gross_monthly(self):
        return (self.basic_salary + self.housing_allowance
                + self.transport_allowance + self.other_allowance)


class PayrollRun(models.Model):
    STATUS = [("draft", "مسودة"), ("posted", "مرحّل")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="payroll_runs")
    name = models.CharField(max_length=80)
    period_start = models.DateField()
    period_end = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    posting = models.ForeignKey("ledger.Posting", null=True, blank=True,
                                on_delete=models.PROTECT, related_name="payroll_runs")
    gross_total = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    insurance_total = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    employer_insurance_total = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    tax_total = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    deductions_total = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    net_total = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "مسير رواتب"
        verbose_name_plural = "مسيرات الرواتب"
        ordering = ["-period_end", "-id"]

    def __str__(self):
        return self.name


class Payslip(models.Model):
    run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name="payslips")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslips")
    basic = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    allowances = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    gross = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    insurance_base = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    insurance_employee = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    insurance_employer = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    tax = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    other_deductions = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    net = models.DecimalField(max_digits=14, decimal_places=4, default=0)

    class Meta:
        unique_together = [("run", "employee")]
        verbose_name = "قسيمة راتب"
        verbose_name_plural = "قسائم الرواتب"
        ordering = ["employee__code"]

    def __str__(self):
        return f"{self.employee.full_name} — {self.run.name}"

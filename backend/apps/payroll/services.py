"""Payroll computation and posting (V3.2 §9).

Tax rules: Income Tax Law 91/2005 as amended by Law 7/2024, published in the
Official Gazette on 21 February 2024 — annual personal exemption 20,000 EGP,
brackets 0 / 10 / 15 / 20 / 22.5 / 25 / 27.5%, and the annual taxable income is
rounded down to the nearest 10 EGP before applying the brackets.

Social insurance: Law 148/2019 rates (employee 11%, employer 18.75%) with the
2025 caps of 2,300 (minimum) and 14,500 (maximum) monthly wage.

These constants are a starting point that an Egyptian accountant must confirm
before real payroll; they are isolated here so a change is one edit.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from django.db import transaction

from apps.accounts.models import Account
from apps.core.permissions import require_permission
from apps.ledger.services import GLLine, PostingError, post_voucher
from apps.payroll.models import Employee, PayrollRun, Payslip

MONEY = Decimal("0.0001")
TWO = Decimal("0.01")

PERSONAL_EXEMPTION = Decimal("20000")
TAX_BRACKETS = [
    (Decimal("40000"), Decimal("0")),
    (Decimal("55000"), Decimal("0.10")),
    (Decimal("70000"), Decimal("0.15")),
    (Decimal("200000"), Decimal("0.20")),
    (Decimal("400000"), Decimal("0.225")),
    (Decimal("1200000"), Decimal("0.25")),
    (None, Decimal("0.275")),
]
INSURANCE_EMPLOYEE_RATE = Decimal("0.11")
INSURANCE_EMPLOYER_RATE = Decimal("0.1875")
INSURANCE_MIN_WAGE = Decimal("2300")
INSURANCE_MAX_WAGE = Decimal("14500")


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def _q2(value) -> Decimal:
    return Decimal(value or 0).quantize(TWO, rounding=ROUND_HALF_UP)


def annual_income_tax(annual_income) -> Decimal:
    """Progressive tax on a yearly salary, after the personal exemption."""
    income = Decimal(annual_income or 0)
    if income <= 0:
        return Decimal("0")
    # The law rounds the annual taxable total down to the nearest 10 EGP.
    income = (income / 10).to_integral_value(rounding=ROUND_DOWN) * 10
    taxable = max(Decimal("0"), income - PERSONAL_EXEMPTION)
    tax, lower = Decimal("0"), Decimal("0")
    for ceiling, rate in TAX_BRACKETS:
        if taxable <= lower:
            break
        upper = taxable if ceiling is None else min(taxable, ceiling)
        tax += (upper - lower) * rate
        lower = upper
    return _q(tax)


def monthly_income_tax(monthly_taxable) -> Decimal:
    """Monthly withholding = the annual tax on twelve months, divided by twelve."""
    return _q2(annual_income_tax(Decimal(monthly_taxable or 0) * 12) / 12)


def insurance_base(gross) -> Decimal:
    """Insurable wage: the gross salary clamped to the legal minimum and maximum."""
    gross = Decimal(gross or 0)
    if gross <= 0:
        return Decimal("0")
    return min(max(gross, INSURANCE_MIN_WAGE), INSURANCE_MAX_WAGE)


def compute_payslip(employee: Employee) -> dict:
    gross = _q(employee.gross_monthly)
    base = insurance_base(gross) if employee.insured else Decimal("0")
    insurance_employee = _q(base * INSURANCE_EMPLOYEE_RATE)
    insurance_employer = _q(base * INSURANCE_EMPLOYER_RATE)
    taxable = gross - insurance_employee
    tax = monthly_income_tax(taxable)
    net = _q(gross - insurance_employee - tax)
    return {
        "employee": employee,
        "basic": _q(employee.basic_salary),
        "allowances": _q(employee.housing_allowance + employee.transport_allowance
                         + employee.other_allowance),
        "gross": gross,
        "insurance_base": _q(base),
        "insurance_employee": insurance_employee,
        "insurance_employer": insurance_employer,
        "tax": tax,
        "other_deductions": Decimal("0"),
        "net": net,
    }


def create_run(company, period_start, period_end, employees=None, name="") -> PayrollRun:
    """Build a draft run with one payslip per active employee."""
    if period_end < period_start:
        raise PostingError("BAD_PERIOD", "نهاية فترة المسير قبل بدايتها.")
    employees = list(employees) if employees is not None else list(
        Employee.objects.filter(company=company, status="active")
    )
    if not employees:
        raise PostingError("NO_EMPLOYEES", "لا يوجد موظفون على رأس العمل.")
    with transaction.atomic():
        run = PayrollRun.objects.create(
            company=company, name=name or f"رواتب {period_end:%m/%Y}",
            period_start=period_start, period_end=period_end,
        )
        for employee in employees:
            data = compute_payslip(employee)
            data.pop("employee")
            Payslip.objects.create(run=run, employee=employee, **data)
        _recalc(run)
    return run


def _recalc(run: PayrollRun) -> PayrollRun:
    from django.db.models import Sum

    totals = run.payslips.aggregate(
        gross=Sum("gross"), insurance=Sum("insurance_employee"),
        employer=Sum("insurance_employer"), tax=Sum("tax"),
        deductions=Sum("other_deductions"), net=Sum("net"),
    )
    run.gross_total = _q(totals["gross"])
    run.insurance_total = _q(totals["insurance"])
    run.employer_insurance_total = _q(totals["employer"])
    run.tax_total = _q(totals["tax"])
    run.deductions_total = _q(totals["deductions"])
    run.net_total = _q(totals["net"])
    run.save(update_fields=["gross_total", "insurance_total", "employer_insurance_total",
                            "tax_total", "deductions_total", "net_total"])
    return run


def _account(company, code):
    account = Account.objects.filter(company=company, code=code).first()
    if account is None:
        raise PostingError("MISSING_ACCOUNT", f"الحساب {code} غير موجود في شجرة الحسابات.")
    return account


def post_run(run: PayrollRun, actor=None, request_id: str = "") -> PayrollRun:
    """Post the run: salary expense against net payable, insurance and tax."""
    if run.status == "posted":
        raise PostingError("ALREADY_POSTED", "هذا المسير مرحّل بالفعل.")
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, run.company, "payroll.post")
    _recalc(run)
    company = run.company
    expense = _account(company, "5102")
    payable = _account(company, "2105")
    insurance = _account(company, "2104")
    tax_account = _account(company, "210302")
    deductions = _account(company, "2102")

    lines = [
        GLLine(account_id=expense.id, debit=run.gross_total + run.employer_insurance_total),
        GLLine(account_id=payable.id, credit=run.net_total),
        GLLine(account_id=insurance.id,
               credit=run.insurance_total + run.employer_insurance_total),
        GLLine(account_id=tax_account.id, credit=run.tax_total),
    ]
    if run.deductions_total:
        lines.append(GLLine(account_id=deductions.id, credit=run.deductions_total))
    with transaction.atomic():
        posting = post_voucher(
            company=company, voucher_type="Payroll Entry", voucher_id=str(run.id),
            posting_date=run.period_end, lines=lines, actor=actor, request_id=request_id,
            permission=None,
        )
        run.status = "posted"
        run.posting = posting
        run.save(update_fields=["status", "posting"])
    return run


def payroll_report(company, date_from=None, date_to=None):
    """Totals per run, for the payroll register screen."""
    runs = PayrollRun.objects.filter(company=company, status="posted")
    if date_from:
        runs = runs.filter(period_end__gte=date_from)
    if date_to:
        runs = runs.filter(period_end__lte=date_to)
    rows = list(runs.order_by("-period_end"))
    totals = {field: sum((getattr(run, field) for run in rows), Decimal("0"))
              for field in ("gross_total", "insurance_total", "employer_insurance_total",
                            "tax_total", "net_total")}
    return {"rows": rows, "totals": totals}

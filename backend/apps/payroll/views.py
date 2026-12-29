"""Payroll screens: employees, runs, payslips and the payroll register."""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.dates import parse_eg_date
from apps.ledger.services import PostingError
from apps.payroll.models import Employee, PayrollRun
from apps.payroll.services import create_run, payroll_report, post_run


def _current_company(request):
    from apps.core.models import Membership

    company_id = request.session.get("company_id")
    if company_id:
        membership = Membership.objects.filter(
            user=request.user, company_id=company_id, is_active=True
        ).first()
        if membership:
            return membership.company
    membership = Membership.objects.filter(user=request.user, is_active=True).first()
    if membership:
        request.session["company_id"] = membership.company_id
        return membership.company
    return None


def _money(value):
    try:
        return Decimal((value or "0").replace(",", ""))
    except InvalidOperation:
        return Decimal("0")


@login_required
def employee_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    if request.method == "POST":
        name = (request.POST.get("full_name") or "").strip()
        code = (request.POST.get("code") or "").strip()
        hire = parse_eg_date(request.POST.get("hire_date")) or date.today()
        if not name or not code:
            messages.error(request, "الكود والاسم مطلوبان.")
        elif Employee.objects.filter(company=company, code=code).exists():
            messages.error(request, "الكود مستخدم بالفعل.")
        else:
            Employee.objects.create(
                company=company, code=code, full_name=name,
                job_title=(request.POST.get("job_title") or "").strip(), hire_date=hire,
                basic_salary=_money(request.POST.get("basic_salary")),
                housing_allowance=_money(request.POST.get("housing_allowance")),
                transport_allowance=_money(request.POST.get("transport_allowance")),
                other_allowance=_money(request.POST.get("other_allowance")),
                insured=bool(request.POST.get("insured")),
            )
            messages.success(request, "تمت إضافة الموظف.")
            return redirect("employee_list")
    employees = list(Employee.objects.filter(company=company))
    return render(request, "payroll/employees.html", {
        "company": company, "employees": employees,
        "gross_total": sum((employee.gross_monthly for employee in employees), Decimal("0")),
    })


@login_required
def run_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    return render(request, "payroll/runs.html", {
        "company": company,
        "runs": PayrollRun.objects.filter(company=company),
        "employee_count": Employee.objects.filter(company=company, status="active").count(),
        "today": date.today().strftime("%d/%m/%Y"),
    })


@login_required
@require_POST
def run_create(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    start = parse_eg_date(request.POST.get("period_start"))
    end = parse_eg_date(request.POST.get("period_end"))
    if start is None or end is None:
        messages.error(request, "حدد بداية ونهاية الفترة.")
        return redirect("run_list")
    try:
        run = create_run(company, start, end, name=(request.POST.get("name") or "").strip())
    except PostingError as exc:
        messages.error(request, exc.message)
        return redirect("run_list")
    return redirect("run_detail", pk=run.pk)


@login_required
def run_detail(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    run = get_object_or_404(PayrollRun, pk=pk, company=company)
    return render(request, "payroll/run_detail.html", {
        "company": company, "run": run, "payslips": run.payslips.select_related("employee"),
    })


@login_required
@require_POST
def run_post(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    run = get_object_or_404(PayrollRun, pk=pk, company=company)
    try:
        post_run(run, actor=request.user)
    except PostingError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "تم ترحيل مسير الرواتب.")
    return redirect("run_detail", pk=run.pk)


@login_required
def payroll_report_view(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    report = payroll_report(company, date_from=date_from, date_to=date_to)
    return render(request, "payroll/report.html", {
        "company": company, "report": report,
        "date_from": date_from.strftime("%d/%m/%Y") if date_from else "",
        "date_to": date_to.strftime("%d/%m/%Y") if date_to else "",
    })

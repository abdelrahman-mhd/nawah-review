"""شاشات التشغيل: الموافقات، الفترات المحاسبية، الفريق، وسجل التدقيق.

عرض وربط فقط: كل فعل ينادي الخدمة القائمة (approve / reject / soft_close_period)
دون أي منطق محاسبي هنا.
"""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core import approvals as approval_service
from apps.core.approvals import ApprovalRequired
from apps.core.dates import parse_eg_date
from apps.core.models import (AccountingPeriod, ApprovalPolicy, ApprovalRequest, AuditLog,
                              FiscalYear, Membership)
from apps.core.permissions import PermissionDenied
from apps.ledger import fiscal
from apps.ledger.fiscal import FiscalError
from apps.ledger.services import PostingError, soft_close_period
from apps.ledger.views import _current_company


@login_required
def approvals_page(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    status = request.GET.get("status") or "pending"
    requests = (
        ApprovalRequest.objects.filter(company=company)
        .select_related("requester", "approver")
        .order_by("-id")
    )
    if status in ("pending", "approved", "rejected"):
        requests = requests.filter(status=status)
    policies = ApprovalPolicy.objects.filter(company=company).order_by("document_type")
    counts = {
        key: ApprovalRequest.objects.filter(company=company, status=key).count()
        for key in ("pending", "approved", "rejected")
    }
    return render(request, "core/approvals.html", {
        "company": company,
        "requests": list(requests[:100]),
        "policies": list(policies),
        "status": status,
        "counts": counts,
    })


@login_required
@require_POST
def approval_decide(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    approval = get_object_or_404(ApprovalRequest, pk=pk, company=company)
    decision = request.POST.get("decision") or "approve"
    note = (request.POST.get("note") or "").strip()
    try:
        if decision == "approve":
            approval_service.approve(approval, request.user, note=note)
            messages.success(request, "تم اعتماد الطلب — العملية صارت مسموحة.")
        else:
            approval_service.reject(approval, request.user, note=note)
            messages.success(request, "تم رفض الطلب.")
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    except Exception as exc:  # خدمة الموافقات ترفع رسائل نصية
        messages.error(request, str(exc))
    return redirect("approvals")


@login_required
def periods_page(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    periods = list(AccountingPeriod.objects.filter(company=company).order_by("-start_date"))
    today = date.today()
    current = next((p for p in periods if p.start_date <= today <= p.end_date), None)
    years = list(FiscalYear.objects.filter(company=company).order_by("-start_date"))
    year_rows = [
        {
            "year": year,
            "preview": fiscal.close_preview(company, year),
            "periods": [p for p in periods if year.start_date <= p.start_date <= year.end_date],
        }
        for year in years
    ]
    latest = years[0] if years else None
    return render(request, "core/periods.html", {
        "company": company,
        "periods": periods,
        "current": current,
        "today": today,
        "years": years,
        "year_rows": year_rows,
        "latest_year": latest,
        "next_start_year": fiscal.next_start_year(company),
        "days_left": (latest.end_date - today).days if latest else None,
        "can_close": bool(latest and latest.end_date < today),
    })


@login_required
@require_POST
def fiscal_year_create(request):
    """إنشاء السنة المالية القادمة بفتراتها (بتحترم شهر بداية السنة)."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    try:
        year = fiscal.create_next_year(company, actor=request.user)
        messages.success(
            request,
            f"أُنشئت السنة المالية «{year.name}» من {year.start_date:%d/%m/%Y} "
            f"إلى {year.end_date:%d/%m/%Y} بفتراتها الشهرية.",
        )
    except (FiscalError, PostingError, PermissionDenied) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("periods")


@login_required
@require_POST
def fiscal_year_close(request, pk):
    """الإقفال السنوي: قيد إقفال للأرباح المحتجزة، ثم قفل فترات السنة نهائيًا."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    year = get_object_or_404(FiscalYear, pk=pk, company=company)
    try:
        posting = fiscal.close_year(company, year, actor=request.user,
                                    request_id=request.headers.get("X-Request-ID", ""))
        messages.success(
            request,
            f"أُقفلت السنة «{year.name}» بقيد إقفال رقم {posting.id}، وفتراتها بقت مقفولة نهائيًا.",
        )
    except (FiscalError, PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("periods")


@login_required
@require_POST
def period_close(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    period = get_object_or_404(AccountingPeriod, pk=pk, company=company)
    try:
        soft_close_period(company, period, actor=request.user,
                          request_id=request.headers.get("X-Request-ID", ""))
        messages.success(request, f"أُقفلت الفترة {period.name} قفلًا ناعمًا — تحتاج صلاحية لإعادة فتحها.")
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("periods")


@login_required
def team_page(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    memberships = (
        Membership.objects.filter(company=company).select_related("user").order_by("role")
    )
    return render(request, "core/team.html", {
        "company": company,
        "memberships": memberships,
    })


@login_required
def audit_page(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    entity = (request.GET.get("entity") or "").strip()
    action = (request.GET.get("action") or "").strip()
    rows = AuditLog.objects.filter(company=company).select_related("actor").order_by("-id")
    if entity:
        rows = rows.filter(entity_type__icontains=entity)
    if action:
        rows = rows.filter(action__icontains=action)
    entities = sorted({value for value in AuditLog.objects.filter(company=company)
                       .values_list("entity_type", flat=True).distinct()})
    return render(request, "core/audit.html", {
        "company": company,
        "rows": list(rows[:200]),
        "entity": entity,
        "action": action,
        "entities": entities,
    })

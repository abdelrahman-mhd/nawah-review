"""شاشة حذف/عكس مجموعة: معاينة أولًا، ثم تنفيذ باختيار صريح وسبب مكتوب."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.core.dates import parse_eg_date
from apps.core.dashboard_ui import _current_company
from apps.core.permissions import membership_for, permissions_for
from apps.ledger.bulk import ACTIONS, DOC_TYPES, BulkError, apply, preview


@login_required
@require_http_methods(["GET", "POST"])
def bulk_tools(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    membership = membership_for(request.user, company)
    if membership is None or "settings.edit" not in permissions_for(membership):
        raise PermissionDenied("أداة الحذف والعكس تحتاج صلاحية تعديل الإعدادات.")

    doc_type = request.POST.get("doc_type") or request.GET.get("doc_type") or "invoice"
    action = request.POST.get("action") or request.GET.get("action") or "delete_drafts"
    if doc_type not in DOC_TYPES:
        doc_type = "invoice"
    if action not in ACTIONS:
        action = "delete_drafts"
    raw_from = (request.POST.get("from_text") or request.GET.get("from_text") or "").strip()
    raw_to = (request.POST.get("to_text") or request.GET.get("to_text") or "").strip()
    date_from = parse_eg_date(raw_from) if raw_from else None
    date_to = parse_eg_date(raw_to) if raw_to else None
    reason = (request.POST.get("reason") or "").strip()

    result = None
    if request.method == "POST" and request.POST.get("confirm") == "1":
        ids = [int(value) for value in request.POST.getlist("ids") if str(value).isdigit()]
        try:
            result = apply(company, doc_type, action, ids, actor=request.user, reason=reason)
            if result["done"]:
                messages.success(request, f"تم التنفيذ على {len(result['done'])} مستند.")
            if result["failed"]:
                messages.error(request, f"فشل {len(result['failed'])} مستند — الأسباب تحت.")
        except BulkError as error:
            messages.error(request, error.message)

    try:
        data = preview(company, doc_type, action, date_from, date_to)
    except BulkError as error:
        messages.error(request, error.message)
        data = {"documents": [], "count": 0, "blocked": 0}

    return render(request, "ledger/bulk_tools.html", {
        "company": company, "active": "bulk_tools",
        "doc_type": doc_type, "action": action, "doc_types": list(DOC_TYPES.items()),
        "actions": list(ACTIONS.items()),
        "from_text": raw_from, "to_text": raw_to, "reason": reason,
        "data": data, "result": result,
    })

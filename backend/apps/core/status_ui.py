"""صفحة حالة النظام — للمالك ومدير النظام فقط."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from apps.core.dashboard_ui import _current_company
from apps.core.permissions import membership_for, permissions_for
from apps.core.status import system_status


@login_required
def system_status_page(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    membership = membership_for(request.user, company)
    if membership is None or "settings.edit" not in permissions_for(membership):
        raise PermissionDenied("صفحة حالة النظام تحتاج صلاحية تعديل الإعدادات.")
    return render(request, "core/system_status.html", {
        "company": company, "active": "system_status", "status": system_status(company),
    })

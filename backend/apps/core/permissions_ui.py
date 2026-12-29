"""شاشة صلاحيات المستندات: جدول الدور × الصلاحية، والفروق فقط تُخزَّن."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.core.dashboard_ui import _current_company
from apps.core.models import DocumentPermission, Membership
from apps.core.permissions import (
    DOCUMENT_PERMISSIONS,
    default_permissions,
    membership_for,
    permissions_for,
)
from apps.core.services import write_audit


@login_required
@require_http_methods(["GET", "POST"])
def document_permissions(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    membership = membership_for(request.user, company)
    if membership is None or "settings.edit" not in permissions_for(membership):
        messages.error(request, "تعديل الصلاحيات يحتاج صلاحية تعديل الإعدادات.")
        return redirect("dashboard")

    roles = [(role, label) for role, label in Membership.ROLES if role != "owner"]

    if request.method == "POST":
        changed = 0
        submitted = set(request.POST.getlist("roles"))
        for role, _label in roles:
            if role not in submitted:
                continue
            for permission, _ptitle in DOCUMENT_PERMISSIONS:
                allowed = request.POST.get(f"{role}:{permission}") in ("on", "1", "true")
                if allowed == (permission in default_permissions(role)):
                    DocumentPermission.objects.filter(company=company, role=role,
                                                      permission=permission).delete()
                    continue
                DocumentPermission.objects.update_or_create(
                    company=company, role=role, permission=permission,
                    defaults={"allowed": allowed})
                changed += 1
        write_audit(company_id=company.id, actor_id=request.user.id, action="permissions.update",
                    entity_type="DocumentPermission", entity_id=str(company.id),
                    after={"overrides": changed})
        messages.success(request, f"تم حفظ الصلاحيات — {changed} فرق عن الافتراضي.")
        return redirect("document_permissions")

    overrides = {(row.role, row.permission): row.allowed
                 for row in DocumentPermission.objects.filter(company=company)}
    matrix = []
    for role, label in roles:
        current = permissions_for(Membership(user=request.user, company=company, role=role))
        matrix.append({
            "role": role,
            "label": label,
            "perms": [{"key": permission, "title": title, "on": permission in current,
                       "custom": (role, permission) in overrides}
                      for permission, title in DOCUMENT_PERMISSIONS],
        })

    return render(request, "core/permissions.html", {
        "company": company,
        "active": "permissions",
        "matrix": matrix,
        "permission_titles": DOCUMENT_PERMISSIONS,
        "override_count": len(overrides),
    })

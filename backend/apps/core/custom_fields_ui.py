"""شاشة تعريف الحقول المخصصة، وحفظ قيمها على المستند."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.core.custom_fields import CustomFieldError, create_field, set_values
from apps.core.dashboard_ui import _current_company
from apps.core.models import CustomField
from apps.core.permissions import membership_for, permissions_for


def _guard(request, company):
    membership = membership_for(request.user, company)
    if membership is None or "settings.edit" not in permissions_for(membership):
        raise PermissionDenied("الحقول المخصصة تحتاج صلاحية تعديل الإعدادات.")


@login_required
@require_http_methods(["GET", "POST"])
def custom_field_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    _guard(request, company)

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "create":
                create_field(company,
                             entity=request.POST.get("entity") or "invoice",
                             key=request.POST.get("key"),
                             label_ar=request.POST.get("label_ar"),
                             field_type=request.POST.get("field_type") or "text",
                             choices=request.POST.get("choices") or "",
                             required=request.POST.get("required") == "on")
                messages.success(request, "تم إضافة الحقل.")
            elif action in ("toggle", "delete"):
                field = get_object_or_404(CustomField, company=company, id=request.POST.get("id"))
                if action == "delete":
                    field.delete()
                    messages.success(request, "تم حذف الحقل وقيمه.")
                else:
                    field.is_active = not field.is_active
                    field.save(update_fields=["is_active"])
                    messages.success(request, "تم تحديث حالة الحقل.")
        except CustomFieldError as error:
            messages.error(request, error.message)
        return redirect("custom_field_list")

    entity = request.GET.get("entity") or "invoice"
    if entity not in dict(CustomField.ENTITIES):
        entity = "invoice"
    return render(request, "core/custom_fields.html", {
        "company": company, "active": "custom_fields", "entity": entity,
        "entities": CustomField.ENTITIES, "types": CustomField.TYPES,
        "fields": CustomField.objects.filter(company=company, entity=entity).order_by("sort_order", "id"),
        "counts": {key: CustomField.objects.filter(company=company, entity=key).count()
                   for key, _ in CustomField.ENTITIES},
    })


def save_invoice_values(request, company, invoice):
    """يُستدعى من صفحة الفاتورة: يحفظ الحقول المخصصة ويعيد الأخطاء للعرض."""
    result = set_values(company, "invoice", invoice.id, request.POST)
    return result

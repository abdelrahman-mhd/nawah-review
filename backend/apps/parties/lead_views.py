"""شاشة العملاء المحتملين: إضافة، تصفية، وتحويل لعميل."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.core.dashboard_ui import _current_company
from apps.core.permissions import has_permission
from apps.parties.leads import LeadError, convert_to_party, create_lead, set_status
from apps.parties.models import Lead


@login_required
@require_http_methods(["GET", "POST"])
def lead_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    can_edit = has_permission(request.user, company, "invoice.create")

    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied("ليس لديك صلاحية إضافة عملاء محتملين.")
        action = request.POST.get("action")
        try:
            if action == "create":
                create_lead(company,
                            name=request.POST.get("name"),
                            phone=request.POST.get("phone"),
                            email=request.POST.get("email"),
                            source=request.POST.get("source") or "other",
                            notes=request.POST.get("notes"))
                messages.success(request, "تم إضافة العميل المحتمل.")
            elif action == "convert":
                lead = Lead.objects.get(company=company, id=request.POST.get("id"))
                party = convert_to_party(lead)
                messages.success(request, f"تم تحويل «{party.name}» لعميل في الأطراف.")
            elif action == "status":
                lead = Lead.objects.get(company=company, id=request.POST.get("id"))
                set_status(lead, request.POST.get("status"))
        except LeadError as error:
            messages.error(request, error.message)
        except Lead.DoesNotExist:
            messages.error(request, "العميل المحتمل غير موجود.")
        return redirect("lead_list")

    status = request.GET.get("s") or ""
    leads = Lead.objects.filter(company=company).select_related("converted_party")
    if status in dict(Lead.STATUSES):
        leads = leads.filter(status=status)
    counts = {key: 0 for key, _ in Lead.STATUSES}
    for row in Lead.objects.filter(company=company).values("status"):
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    return render(request, "parties/leads.html", {
        "company": company,
        "active": "leads",
        "leads": leads[:200],
        "status": status,
        "counts": counts,
        "statuses": Lead.STATUSES,
        "sources": Lead.SOURCES,
        "can_edit": can_edit,
    })

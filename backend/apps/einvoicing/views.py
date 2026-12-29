"""E-invoicing screen: profile, document list and submission."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.einvoicing.builder import DocumentError
from apps.einvoicing.models import EtaDocument, EtaProfile
from apps.einvoicing.services import prepare, submit, submit_pending
from apps.ledger.models import Invoice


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


@login_required
def eta_home(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    profile, _ = EtaProfile.objects.get_or_create(company=company)
    if request.method == "POST":
        for field in ("tax_registration_number", "activity_code", "branch_id", "governate",
                      "region_city", "street", "building_number", "environment"):
            setattr(profile, field, (request.POST.get(field) or "").strip())
        profile.is_active = bool(request.POST.get("is_active"))
        profile.save()
        messages.success(request, "تم حفظ ملف الفاتورة الإلكترونية.")
        return redirect("eta_home")

    documents = EtaDocument.objects.filter(invoice__company=company).select_related("invoice")
    pending = Invoice.objects.filter(company=company, kind="sales", posting__isnull=False).exclude(
        eta_document__isnull=False)
    return render(request, "einvoicing/home.html", {
        "company": company, "profile": profile, "documents": documents, "pending": pending[:50],
        "pending_count": pending.count(),
    })


@login_required
@require_POST
def eta_prepare(request, invoice_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    invoice = get_object_or_404(Invoice, pk=invoice_id, company=company)
    try:
        prepare(invoice)
    except DocumentError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "تم تجهيز المستند للإرسال.")
    return redirect("eta_home")


@login_required
@require_POST
def eta_submit(request, document_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    document = get_object_or_404(EtaDocument, pk=document_id, invoice__company=company)
    submit(document)
    if document.status == "accepted":
        messages.success(request, f"قُبل المستند ({document.eta_uuid}).")
    else:
        messages.error(request, f"رُفض المستند: {document.last_error}")
    return redirect("eta_home")


@login_required
@require_POST
def eta_submit_all(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    summary = submit_pending(company)
    messages.success(request, f"مقبول {summary['accepted']} — مرفوض {summary['rejected']}.")
    return redirect("eta_home")

"""شاشات تذاكر الدعم: القائمة، الإنشاء، والتفاصيل مع سجل الملاحظات والحالات."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.core.dashboard_ui import _current_company
from apps.core.permissions import membership_for
from apps.support.models import Ticket
from apps.support.services import TRANSITIONS, TicketError, add_note, create_ticket, set_status


def _member(request, company):
    membership = membership_for(request.user, company)
    if membership is None:
        raise PermissionDenied("لست عضوًا في هذه الشركة.")
    return membership


@login_required
@require_http_methods(["GET", "POST"])
def ticket_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    _member(request, company)

    if request.method == "POST":
        try:
            create_ticket(company,
                          subject=request.POST.get("subject"),
                          body=request.POST.get("body"),
                          customer_name=request.POST.get("customer_name"),
                          channel=request.POST.get("channel") or "other",
                          priority=request.POST.get("priority") or "normal",
                          author=request.user)
            messages.success(request, "تم فتح التذكرة.")
        except TicketError as error:
            messages.error(request, error.message)
        return redirect("ticket_list")

    status = request.GET.get("s") or ""
    tickets = Ticket.objects.filter(company=company).select_related("assignee")
    if status in dict(Ticket.STATUSES):
        tickets = tickets.filter(status=status)
    counts = {key: 0 for key, _ in Ticket.STATUSES}
    for row in Ticket.objects.filter(company=company).values("status"):
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    open_count = counts["open"] + counts["in_progress"] + counts["waiting"]

    return render(request, "support/tickets.html", {
        "company": company, "active": "tickets", "tickets": tickets[:200],
        "status": status, "counts": counts, "open_count": open_count,
        "statuses": Ticket.STATUSES, "channels": Ticket.CHANNELS,
        "priorities": Ticket.PRIORITIES,
    })


@login_required
@require_http_methods(["GET", "POST"])
def ticket_detail(request, ticket_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    _member(request, company)
    ticket = get_object_or_404(Ticket, company=company, id=ticket_id)

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "note":
                add_note(ticket, request.POST.get("body"), actor=request.user)
                messages.success(request, "تم إضافة الملاحظة.")
            elif action == "status":
                set_status(ticket, request.POST.get("status"), actor=request.user,
                           note=request.POST.get("note") or "")
                messages.success(request, f"الحالة بقت: {ticket.get_status_display()}.")
        except TicketError as error:
            messages.error(request, error.message)
        return redirect("ticket_detail", ticket_id=ticket.id)

    return render(request, "support/ticket_detail.html", {
        "company": company, "active": "tickets", "ticket": ticket,
        "notes": ticket.notes.select_related("author"),
        "next_statuses": [(key, label) for key, label in Ticket.STATUSES
                          if key in TRANSITIONS.get(ticket.status, set())],
    })

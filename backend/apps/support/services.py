"""خدمات التذاكر: الترقيم لكل شركة، والانتقالات المسموحة بين الحالات."""
from django.db import transaction
from django.utils import timezone

from apps.support.models import Ticket, TicketNote


class TicketError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


# من حالة → الحالات المسموح الانتقال إليها
TRANSITIONS = {
    "open": {"in_progress", "waiting", "closed"},
    "in_progress": {"waiting", "resolved", "open"},
    "waiting": {"in_progress", "resolved", "closed"},
    "resolved": {"closed", "open"},
    "closed": {"open"},
}


@transaction.atomic
def create_ticket(company, *, subject, body="", customer_name="", channel="other",
                  priority="normal", assignee=None, author=None):
    subject = (subject or "").strip()
    if not subject:
        raise TicketError("موضوع التذكرة مطلوب.")
    if channel not in dict(Ticket.CHANNELS):
        raise TicketError("قناة غير معروفة.")
    if priority not in dict(Ticket.PRIORITIES):
        raise TicketError("أولوية غير معروفة.")
    last = (Ticket.objects.filter(company=company).order_by("-number")
            .values_list("number", flat=True).first()) or 0
    ticket = Ticket.objects.create(company=company, number=last + 1, subject=subject,
                                   body=(body or "").strip(),
                                   customer_name=(customer_name or "").strip(),
                                   channel=channel, priority=priority, assignee=assignee)
    if body and body.strip():
        TicketNote.objects.create(ticket=ticket, body=body.strip(), author=author)
    return ticket


@transaction.atomic
def set_status(ticket, status, *, actor=None, note=""):
    if status not in dict(Ticket.STATUSES):
        raise TicketError("حالة غير معروفة.")
    if status == ticket.status:
        return ticket
    allowed = TRANSITIONS.get(ticket.status, set())
    if status not in allowed:
        raise TicketError(
            f"لا يمكن الانتقال من «{ticket.get_status_display()}» إلى «{dict(Ticket.STATUSES)[status]}» مباشرة.")
    previous = ticket.get_status_display()
    ticket.status = status
    if status == "resolved":
        ticket.resolved_at = timezone.now()
    elif status != "resolved":
        ticket.resolved_at = None
    ticket.save(update_fields=["status", "resolved_at", "updated_at"])
    TicketNote.objects.create(
        ticket=ticket, kind="status", author=actor,
        body=note.strip() or f"{previous} ← {ticket.get_status_display()}")
    return ticket


@transaction.atomic
def add_note(ticket, body, *, actor=None):
    body = (body or "").strip()
    if not body:
        raise TicketError("الملاحظة فاضية.")
    if ticket.status == "closed":
        raise TicketError("التذكرة مغلقة — أعد فتحها قبل إضافة ملاحظة.")
    note = TicketNote.objects.create(ticket=ticket, body=body, author=actor)
    ticket.save(update_fields=["updated_at"])
    return note

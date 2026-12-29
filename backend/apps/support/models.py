"""تذاكر الدعم: طلب واحد لكل مشكلة، وحالات محددة تمنع القفز العشوائي."""
from django.conf import settings
from django.db import models

from apps.core.models import Company


class Ticket(models.Model):
    CHANNELS = [("phone", "هاتف"), ("whatsapp", "واتساب"), ("email", "بريد"),
                ("walkin", "زيارة"), ("other", "أخرى")]
    PRIORITIES = [("low", "منخفضة"), ("normal", "عادية"), ("high", "عالية"), ("urgent", "عاجلة")]
    STATUSES = [("open", "مفتوحة"), ("in_progress", "قيد المعالجة"), ("waiting", "بانتظار العميل"),
                ("resolved", "تم الحل"), ("closed", "مغلقة")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="tickets")
    number = models.PositiveIntegerField(default=0)
    subject = models.CharField("الموضوع", max_length=200)
    body = models.TextField("التفاصيل", blank=True, default="")
    customer_name = models.CharField("العميل", max_length=200, blank=True, default="")
    channel = models.CharField(max_length=12, choices=CHANNELS, default="other")
    priority = models.CharField(max_length=8, choices=PRIORITIES, default="normal")
    status = models.CharField(max_length=12, choices=STATUSES, default="open")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="support_tickets")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "تذكرة دعم"
        verbose_name_plural = "تذاكر الدعم"
        ordering = ["-created_at"]
        unique_together = [("company", "number")]

    @property
    def ref(self):
        return f"T-{self.number:04d}"

    def __str__(self):
        return f"{self.ref} {self.subject}"


class TicketNote(models.Model):
    KINDS = [("note", "ملاحظة"), ("status", "تغيير حالة")]
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="notes")
    body = models.TextField()
    kind = models.CharField(max_length=8, choices=KINDS, default="note")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="ticket_notes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "ملاحظة تذكرة"
        verbose_name_plural = "ملاحظات التذاكر"
        ordering = ["created_at"]

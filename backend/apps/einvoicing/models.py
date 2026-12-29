"""E-invoicing records: issuer profile and submitted documents.

Provenance: original code. The document shape follows the Egyptian Tax
Authority eInvoicing SDK, Invoice v1.0 (https://sdk.invoicing.eta.gov.eg/
documents/invoice-v1-0/) and the submission API POST /api/v1.0/documentsubmissions/.
"""
from django.db import models

from apps.core.models import Company


class EtaProfile(models.Model):
    """What the tax authority needs to know about the issuer."""
    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="eta_profile")
    tax_registration_number = models.CharField(max_length=30, blank=True, default="")
    activity_code = models.CharField(max_length=20, blank=True, default="")
    branch_id = models.CharField(max_length=20, blank=True, default="0")
    governate = models.CharField(max_length=60, blank=True, default="")
    region_city = models.CharField(max_length=60, blank=True, default="")
    street = models.CharField(max_length=120, blank=True, default="")
    building_number = models.CharField(max_length=20, blank=True, default="")
    environment = models.CharField(max_length=10, choices=[("sandbox", "تجريبي"), ("production", "إنتاج")],
                                   default="sandbox")
    is_active = models.BooleanField(default=False)

    class Meta:
        verbose_name = "ملف الفاتورة الإلكترونية"
        verbose_name_plural = "ملفات الفاتورة الإلكترونية"

    def __str__(self):
        return f"{self.company_id}: {self.tax_registration_number}"

    @property
    def ready(self) -> bool:
        return bool(self.is_active and self.tax_registration_number and self.activity_code)


class EtaDocument(models.Model):
    STATUS = [
        ("draft", "مجهّز"),
        ("queued", "في قائمة الإرسال"),
        ("submitted", "مُرسل"),
        ("accepted", "مقبول"),
        ("rejected", "مرفوض"),
    ]
    invoice = models.OneToOneField("ledger.Invoice", on_delete=models.CASCADE, related_name="eta_document")
    document_uuid = models.CharField(max_length=36, unique=True)
    internal_id = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    payload = models.JSONField(default=dict)
    submission_uuid = models.CharField(max_length=40, blank=True, default="")
    eta_uuid = models.CharField(max_length=40, blank=True, default="")
    long_id = models.CharField(max_length=80, blank=True, default="")
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "مستند إلكتروني"
        verbose_name_plural = "مستندات إلكترونية"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.internal_id} [{self.status}]"

"""Customers and suppliers with credit limits (V3.2 §5.2).

Provenance: original code. Personal identifiers live here; field-level
encryption is not implemented yet, so only non-sensitive fields are stored.
"""
from django.db import models

from apps.core.models import Company


class Party(models.Model):
    KINDS = [("customer", "عميل"), ("supplier", "مورد"), ("both", "عميل ومورد")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="parties")
    kind = models.CharField(max_length=10, choices=KINDS, default="customer")
    name = models.CharField("الاسم", max_length=200)
    phone_encrypted = models.TextField(blank=True, default="")
    phone_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    email = models.EmailField(blank=True, default="")
    tax_id = models.CharField("الرقم الضريبي", max_length=30, blank=True, default="")
    credit_limit = models.DecimalField("حد الائتمان", max_digits=18, decimal_places=4, default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "طرف"
        verbose_name_plural = "العملاء والموردون"
        ordering = ["name"]
        unique_together = [("company", "name", "kind")]

    @property
    def phone(self):
        from apps.core.crypto import decrypt

        return decrypt(self.phone_encrypted)

    def set_phone(self, value):
        from apps.core.crypto import blind_index, encrypt

        self.phone_encrypted = encrypt(value)
        self.phone_hash = blind_index(value)

    def __str__(self):
        return self.name


class Lead(models.Model):
    """عميل محتمل قبل أن يصبح طرفًا — الشاشة الوحيدة التي تُدخله، والتحويل يُنشئ Party."""

    SOURCES = [("call", "مكالمة"), ("visit", "زيارة"), ("referral", "ترشيح"),
               ("social", "سوشيال"), ("other", "أخرى")]
    STATUSES = [("new", "جديد"), ("contacted", "تم التواصل"), ("qualified", "مؤهل"),
                ("won", "تحوّل لعميل"), ("lost", "مفقود")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="leads")
    name = models.CharField("الاسم", max_length=200)
    phone_encrypted = models.TextField(blank=True, default="")
    phone_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    email = models.EmailField(blank=True, default="")
    source = models.CharField(max_length=12, choices=SOURCES, default="other")
    status = models.CharField(max_length=12, choices=STATUSES, default="new")
    notes = models.TextField(blank=True, default="")
    converted_party = models.ForeignKey("parties.Party", null=True, blank=True,
                                        on_delete=models.SET_NULL, related_name="leads")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "عميل محتمل"
        verbose_name_plural = "عملاء محتملون"
        ordering = ["-created_at"]

    @property
    def phone(self):
        from apps.core.crypto import decrypt

        return decrypt(self.phone_encrypted)

    def set_phone(self, value):
        from apps.core.crypto import blind_index, encrypt

        self.phone_encrypted = encrypt(value)
        self.phone_hash = blind_index(value)

    def __str__(self):
        return self.name

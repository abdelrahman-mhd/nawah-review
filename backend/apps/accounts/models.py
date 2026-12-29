"""Chart of accounts (tree kept as materialised path + parent link).

Provenance: original code. Design reference: NAWAH V3.2 §3.3, §5.1.
Portability note: text path instead of the ltree extension so the engine runs
on any PostgreSQL build; tree queries use path prefix / recursive CTEs.
"""
from django.db import models

from apps.core.models import Company


class Account(models.Model):
    ROOT_TYPES = [
        ("asset", "أصول"),
        ("liability", "التزامات"),
        ("equity", "حقوق ملكية"),
        ("income", "إيرادات"),
        ("expense", "مصروفات"),
    ]
    ACCOUNT_TYPES = [
        ("receivable", "مدينون"),
        ("payable", "دائنون"),
        ("bank", "بنك"),
        ("cash", "نقدية"),
        ("stock", "مخزون"),
        ("tax", "ضرائب"),
        ("other", "أخرى"),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="accounts")
    code = models.CharField("الكود", max_length=20)
    name_ar = models.CharField("الاسم", max_length=200)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                               related_name="children")
    path = models.CharField(max_length=400, default="", db_index=True)
    depth = models.PositiveSmallIntegerField(default=0)
    root_type = models.CharField(max_length=20, choices=ROOT_TYPES)
    report_type = models.CharField(max_length=20, default="balance_sheet")
    account_type = models.CharField(max_length=20, choices=ACCOUNT_TYPES, default="other")
    currency_code = models.CharField(max_length=3, blank=True, default="")
    is_group = models.BooleanField(default=False)
    is_frozen = models.BooleanField(default=False)
    balance_must_be = models.CharField(max_length=10, blank=True, default="")
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]
        verbose_name = "حساب"
        verbose_name_plural = "شجرة الحسابات"

    def __str__(self):
        return f"{self.code} - {self.name_ar}"

    def save(self, *args, **kwargs):
        self.report_type = "profit_and_loss" if self.root_type in ("income", "expense") else "balance_sheet"
        if self.parent:
            self.path = f"{self.parent.path}{self.code}/"
            self.depth = self.parent.depth + 1
        else:
            self.path = f"{self.code}/"
            self.depth = 0
        super().save(*args, **kwargs)

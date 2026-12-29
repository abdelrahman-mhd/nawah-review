"""Core tenancy, periods, audit chain and outbox.

Provenance: original code. Design reference: NAWAH V3.2 §3.2, §4.4, §11.2.
No ERPNext/Frappe source is copied in this module.
"""
from django.conf import settings
from django.db import models


class Company(models.Model):
    name_ar = models.CharField("اسم الشركة", max_length=200)
    currency_code = models.CharField("العملة", max_length=3, default="EGP")
    fiscal_year_start_month = models.PositiveSmallIntegerField("شهر بداية السنة المالية", default=1)
    retained_earnings_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", verbose_name="حساب الأرباح المحتجزة",
    )
    round_off_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", verbose_name="حساب فروق التقريب",
    )
    default_cost_center = models.ForeignKey(
        "ledger.CostCenter", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", verbose_name="مركز التكلفة الافتراضي",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "شركة"
        verbose_name_plural = "الشركات"

    def __str__(self):
        return self.name_ar


class Membership(models.Model):
    ROLES = [
        ("owner", "مالك الشركة"),
        ("system_admin", "مدير النظام"),
        ("accountant", "محاسب"),
        ("treasurer", "أمين الخزينة"),
        ("sales", "مبيعات"),
        ("purchasing", "مشتريات"),
        ("storekeeper", "أمين المخزن"),
        ("hr", "موارد بشرية"),
        ("payroll_officer", "مسؤول الرواتب"),
        ("auditor", "مراجع"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=20, choices=ROLES, default="owner")
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("user", "company")]
        verbose_name = "عضوية"
        verbose_name_plural = "العضويات"


class DocumentPermission(models.Model):
    """Per-company override of the built-in role matrix (V3.2 §6.1).

    Only rows that differ from the built-in default are stored, so an empty
    table means "every role keeps its factory permissions".
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="document_permissions")
    role = models.CharField(max_length=20, choices=Membership.ROLES)
    permission = models.CharField(max_length=40)
    allowed = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "role", "permission")]
        verbose_name = "صلاحية مستند"
        verbose_name_plural = "صلاحيات المستندات"

    def __str__(self):
        return f"{self.role}:{self.permission}={'on' if self.allowed else 'off'}"


class FiscalYear(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="fiscal_years")
    name = models.CharField(max_length=50)
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        unique_together = [("company", "name")]
        verbose_name = "سنة مالية"
        verbose_name_plural = "السنوات المالية"

    def __str__(self):
        return f"{self.name} ({self.start_date} → {self.end_date})"


class AccountingPeriod(models.Model):
    STATUS = [("open", "مفتوحة"), ("soft_closed", "مقفولة قفلًا ناعمًا"), ("hard_closed", "مقفولة")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="periods")
    name = models.CharField(max_length=60)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS, default="open")

    class Meta:
        verbose_name = "فترة محاسبية"
        verbose_name_plural = "الفترات المحاسبية"


class NumberSequence(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    doc_type = models.CharField(max_length=30)
    fiscal_year = models.CharField(max_length=20)
    prefix = models.CharField(max_length=20, default="")
    next_value = models.PositiveIntegerField(default=1)

    class Meta:
        unique_together = [("company", "doc_type", "fiscal_year")]

    def take(self) -> str:
        """Reserve the next number under a row lock.

        Opens its own transaction when the caller has none, so a forgotten
        atomic block degrades to a short lock instead of a hard error.
        """
        from django.db import transaction

        with transaction.atomic():
            row = NumberSequence.objects.select_for_update().get(pk=self.pk)
            value = row.next_value
            row.next_value = value + 1
            row.save(update_fields=["next_value"])
        return f"{row.prefix}{row.fiscal_year}-{value:06d}"


class AuditChain(models.Model):
    """One hash chain per company, plus an independent chain for system events."""
    SCOPE = [("company", "شركة"), ("system", "النظام")]
    scope_type = models.CharField(max_length=10, choices=SCOPE)
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.PROTECT)
    last_seq = models.BigIntegerField(default=0)
    last_hash = models.CharField(max_length=64, default="")

    class Meta:
        unique_together = [("scope_type", "company")]
        verbose_name = "سلسلة تدقيق"
        verbose_name_plural = "سلاسل التدقيق"

    @classmethod
    def for_company(cls, company_id: int):
        obj, _ = cls.objects.get_or_create(scope_type="company", company_id=company_id)
        return obj


class AuditLog(models.Model):
    """Append-only audit row, written inside the same transaction as the change."""
    chain = models.ForeignKey(AuditChain, on_delete=models.PROTECT, related_name="entries")
    chain_seq = models.BigIntegerField()
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=60)
    entity_type = models.CharField(max_length=60)
    entity_id = models.CharField(max_length=64)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default="")
    payload_version = models.PositiveSmallIntegerField(default=1)
    hash_algo = models.CharField(max_length=20, default="sha256-v1")
    created_at = models.DateTimeField(auto_now_add=True)
    prev_hash = models.CharField(max_length=64, default="")
    row_hash = models.CharField(max_length=64, default="")

    class Meta:
        unique_together = [("chain", "chain_seq")]
        verbose_name = "سجل تدقيق"
        verbose_name_plural = "سجل التدقيق"


class OutboxEvent(models.Model):
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.CASCADE)
    event_type = models.CharField(max_length=60)
    entity_type = models.CharField(max_length=60)
    entity_id = models.CharField(max_length=64)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    next_attempt_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["processed_at", "created_at"])]


class ApprovalPolicy(models.Model):
    """A threshold above which a document operation needs an approval."""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="approval_policies")
    document_type = models.CharField(max_length=40)
    operation = models.CharField(max_length=40)
    threshold = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    approver_role = models.CharField(max_length=30, default="owner")
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "document_type", "operation")]
        verbose_name = "سياسة موافقة"
        verbose_name_plural = "سياسات الموافقة"


class ApprovalRequest(models.Model):
    STATUS = [("pending", "معلّق"), ("approved", "معتمد"), ("rejected", "مرفوض")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="approval_requests")
    document_type = models.CharField(max_length=40)
    operation = models.CharField(max_length=40)
    document_id = models.CharField(max_length=64, blank=True, default="")
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                  related_name="approval_requests")
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.PROTECT, related_name="approvals_given")
    status = models.CharField(max_length=20, choices=STATUS, default="pending")
    reason = models.TextField(blank=True, default="")
    note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "طلب موافقة"
        verbose_name_plural = "طلبات الموافقة"
        ordering = ["-id"]


class MFADevice(models.Model):
    """A confirmed TOTP device for one user (V3.2 §6.1)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="mfa_device")
    secret_encrypted = models.TextField()
    backup_codes = models.JSONField(default=list)  # sha256 hashes, each single-use
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_step = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "جهاز تحقق ثنائي"
        verbose_name_plural = "أجهزة التحقق الثنائي"

    @property
    def confirmed(self) -> bool:
        return self.confirmed_at is not None

    def secret(self) -> str:
        from apps.core.crypto import decrypt

        return decrypt(self.secret_encrypted)

    def set_secret(self, value: str) -> None:
        from apps.core.crypto import encrypt

        self.secret_encrypted = encrypt(value)

    def __str__(self):
        return f"MFA:{self.user_id}"

class ImportBatch(models.Model):
    """دفعة استيراد: الملف يُقرأ ويُتحقَّق مرة، ثم يُنفَّذ من نفس الدفعة (الخطة §٤٫٢).

    المعاينة تُحفظ هنا (السطور الصالحة والأخطاء) فلا يحتاج المستخدم لرفع الملف
    مرتين، ويبقى أثر لما استُورد ومتى وبواسطة مَن.
    """
    KINDS = [("parties", "عملاء وموردون"), ("items", "أصناف")]
    STATUS = [("preview", "معاينة"), ("done", "تم الاستيراد")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="import_batches")
    kind = models.CharField(max_length=10, choices=KINDS)
    filename = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS, default="preview")
    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    error_rows = models.PositiveIntegerField(default=0)
    created_rows = models.PositiveIntegerField(default=0)
    rows_json = models.JSONField(default=list)
    errors_json = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "دفعة استيراد"
        verbose_name_plural = "دفعات الاستيراد"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.filename or self.pk}"


class Notification(models.Model):
    """تنبيه داخلي على حدث، له رابط للمستند الذي أنشأه (الخطة §٢٫٩)."""
    KINDS = [("invoice", "فاتورة"), ("receipt", "استلام"), ("reorder", "صنف ناقص"),
             ("approval", "موافقة"), ("other", "أخرى")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="notifications")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                             on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=20, choices=KINDS, default="other")
    title = models.CharField(max_length=200)
    body = models.CharField(max_length=300, blank=True, default="")
    url = models.CharField(max_length=300, blank=True, default="")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "تنبيه"
        verbose_name_plural = "التنبيهات"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["company", "is_read", "-created_at"]),
        ]

    def __str__(self):
        return self.title


class CustomField(models.Model):
    """حقل يعرّفه العميل على مستند أو طرف — التعريف هنا، والقيم في CustomFieldValue."""

    ENTITIES = [("invoice", "فواتير"), ("party", "أطراف"), ("item", "أصناف")]
    TYPES = [("text", "نص"), ("number", "رقم"), ("date", "تاريخ"), ("choice", "اختيار")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="custom_fields")
    entity = models.CharField(max_length=12, choices=ENTITIES)
    key = models.SlugField(max_length=40)
    label_ar = models.CharField("الاسم المعروض", max_length=80)
    field_type = models.CharField(max_length=8, choices=TYPES, default="text")
    choices = models.CharField("خيارات (مفصولة بفاصلة)", max_length=300, blank=True, default="")
    required = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = "حقل مخصص"
        verbose_name_plural = "حقول مخصصة"
        ordering = ["sort_order", "id"]
        unique_together = [("company", "entity", "key")]

    def choice_list(self):
        return [part.strip() for part in (self.choices or "").split(",") if part.strip()]

    def __str__(self):
        return f"{self.label_ar} ({self.entity}.{self.key})"


class CustomFieldValue(models.Model):
    field = models.ForeignKey(CustomField, on_delete=models.CASCADE, related_name="values")
    entity_id = models.PositiveBigIntegerField()
    value = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "قيمة حقل مخصص"
        verbose_name_plural = "قيم الحقول المخصصة"
        unique_together = [("field", "entity_id")]


class CompanyApp(models.Model):
    """تفعيل تطبيق لشركة — صف واحد لكل تطبيق لكل شركة عند أول تغيير عن الافتراضي.

    غياب الصف معناه «زي الافتراضي» (apps.core.app_registry.DEFAULT_KEYS)، فالشِركات
    القديمة بتاخد الافتراضي من غير أي ترحيل بيانات.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="apps")
    app_key = models.CharField(max_length=40)
    enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تفعيل تطبيق"
        verbose_name_plural = "تفعيل التطبيقات"
        unique_together = [("company", "app_key")]
        ordering = ["app_key"]

    def __str__(self):
        return f"{self.company_id}:{self.app_key}={'on' if self.enabled else 'off'}"

class PlatformApp(models.Model):
    """تطبيق يضيفه أدمن المنصة للسجل من غير كود.

    المستخدم النهائي بيفعّل/يوقف بس (CompanyApp). الإضافة من هنا: اسم، أيقونة،
    تطبيق أب، شاشات/روابط، وافتراضي. الشاشات إما اسم مسار موجود في الكود، أو
    مسار URL جاهز زي "/restaurant/tables/" — والتطبيق بيحمي المسار ده زي أي
    تطبيق تاني.
    """

    key = models.SlugField("المفتاح", max_length=40, unique=True)
    name = models.CharField("الاسم", max_length=80)
    tagline = models.CharField("سطر تعريفي", max_length=120, blank=True)
    desc = models.TextField("الوصف", blank=True)
    icon = models.CharField("الأيقونة", max_length=20, default="grid")
    parent_key = models.CharField("التطبيق الأب", max_length=40, blank=True)
    default = models.BooleanField("مفعّل افتراضيًا", default=False)
    required = models.BooleanField("أساسي (مينفعش يتوقف)", default=False)
    order = models.PositiveSmallIntegerField("الترتيب", default=100)
    is_active = models.BooleanField("ظاهر في الكتالوج", default=True)
    screens = models.JSONField("الشاشات", default=list, blank=True)
    defaults = models.JSONField("الافتراضيات", default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تطبيق المنصة"
        verbose_name_plural = "تطبيقات المنصة"
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.name} ({self.key})"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from apps.core import app_catalog

        app_catalog.invalidate()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        from apps.core import app_catalog

        app_catalog.invalidate()

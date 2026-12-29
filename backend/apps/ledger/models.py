"""Ledger models: posting header, GL entries, manual journal entries.

Provenance: original code. Design reference: NAWAH V3.2 §3.3, §3.6, §4.
Append-only invariants are enforced by PostgreSQL triggers
(migrations/0002_ledger_integrity.py), not only by application code.
"""
from django.conf import settings
from django.db import models

from apps.accounts.models import Account
from apps.core.models import Company


class CostCenter(models.Model):
    """مركز التكلفة: البُعد الذي يعرف أي فرع أو قسم تحمّل المصروف (الخطة §٢٫٨).

    شجرة داخل المنشأة: المركز الأب يجمع أبناءه في التقارير. لا يُحذف مركز له
    حركة (PROTECT من الدفتر)؛ يُغلق بـis_active فقط وتبقى تقاريره التاريخية.
    """
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="cost_centers")
    name = models.CharField(max_length=120)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                               related_name="children")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "مركز تكلفة"
        verbose_name_plural = "مراكز التكلفة"
        ordering = ["name"]
        unique_together = [("company", "parent", "name")]
        indexes = [models.Index(fields=["company", "is_active"])]

    def __str__(self):
        return self.name

    @property
    def path(self) -> str:
        return f"{self.parent.path}/{self.id}" if self.parent_id else f"/{self.id}/"


class Posting(models.Model):
    STATUS = [("committed", "مرحّل"), ("reversed", "ملغى بالعكس")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="postings")
    voucher_type = models.CharField(max_length=40)
    voucher_id = models.CharField(max_length=64)
    voucher_revision = models.PositiveIntegerField(default=1)
    posting_date = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS, default="committed")
    total_debit = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    total_credit = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    currency_code = models.CharField(max_length=3, default="EGP")
    reversal_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="reversals")
    reversed_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        unique_together = [("company", "voucher_type", "voucher_id", "voucher_revision")]
        indexes = [models.Index(fields=["company", "posting_date"])]

    def __str__(self):
        return f"{self.voucher_type}:{self.voucher_id} #{self.voucher_revision}"


class GLEntry(models.Model):
    """Append-only ledger row: no deleted_at, no update path (DB triggers block both)."""
    posting = models.ForeignKey(Posting, on_delete=models.PROTECT, related_name="entries")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="gl_entries")
    line_no = models.PositiveIntegerField()
    posting_date = models.DateField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="gl_entries")
    cost_center = models.ForeignKey("ledger.CostCenter", null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="gl_entries")
    party_type = models.CharField(max_length=20, blank=True, default="")
    party_id = models.CharField(max_length=64, blank=True, default="")
    debit = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    credit = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    currency_code = models.CharField(max_length=3, default="EGP")
    debit_fc = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    credit_fc = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    txn_currency = models.CharField(max_length=3, blank=True, default="")
    txn_rate = models.DecimalField(max_digits=18, decimal_places=8, default=1)
    against = models.TextField(blank=True, default="")
    against_voucher_type = models.CharField(max_length=40, blank=True, default="")
    against_voucher_id = models.CharField(max_length=64, blank=True, default="")
    voucher_detail_id = models.CharField(max_length=64, blank=True, default="")
    is_opening = models.BooleanField(default=False)
    is_advance = models.BooleanField(default=False)
    fiscal_year = models.CharField(max_length=20, blank=True, default="")
    remarks = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        unique_together = [("posting", "line_no")]
        indexes = [
            models.Index(fields=["company", "posting_date"]),
            models.Index(fields=["company", "account", "posting_date"]),
            models.Index(fields=["company", "cost_center", "posting_date"],
                         name="gl_company_cc_date_idx"),
        ]


class JournalEntry(models.Model):
    KIND = [
        ("general", "قيد يومية"),
        ("opening", "قيد افتتاحي"),
        ("bank", "قيد بنكي"),
        ("adjustment", "قيد تسوية"),
    ]
    STATUS = [("draft", "مسودة"), ("posted", "معتمد"), ("reversed", "ملغى")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="journal_entries")
    doc_number = models.CharField(max_length=30, blank=True, default="")
    kind = models.CharField(max_length=20, choices=KIND, default="general")
    posting_date = models.DateField()
    notes = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    posting = models.ForeignKey(Posting, null=True, blank=True, on_delete=models.PROTECT)
    reversal_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="reversals")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "قيد يومية"
        verbose_name_plural = "قيود اليومية"
        ordering = ["-id"]

    def __str__(self):
        return self.doc_number or f"JE#{self.pk}"


class JournalLine(models.Model):
    journal = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT)
    debit = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    credit = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    description = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        unique_together = [("journal", "line_no")]
        ordering = ["line_no"]


class Invoice(models.Model):
    STATUS = [("draft", "مسودة"), ("posted", "معتمد"), ("paid", "مدفوعة"),
              ("partially_returned", "مرتجع جزئيًا"), ("returned", "مرتجع"), ("cancelled", "ملغى")]
    KINDS = [("sales", "فاتورة بيع"), ("purchase", "فاتورة شراء")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="invoices")
    kind = models.CharField(max_length=10, choices=KINDS, default="sales")
    doc_number = models.CharField(max_length=30, blank=True, default="")
    customer_name = models.CharField(max_length=200)  # customer for sales, supplier for purchases
    party = models.ForeignKey("parties.Party", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="invoices")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="invoices")
    tax_template = models.ForeignKey("ledger.TaxTemplate", null=True, blank=True,
                                     on_delete=models.PROTECT, related_name="invoices")
    posting_date = models.DateField()
    tax_rate = models.DecimalField(max_digits=6, decimal_places=4, default=0)
    discount_type = models.CharField(max_length=10, default="none")  # none | percent | amount
    discount_value = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    discount_on = models.CharField(max_length=10, default="net")  # net | gross
    prices_include_tax = models.BooleanField(default=False)
    rounding = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    round_to_egp = models.BooleanField(default=False)
    discount_total = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    net_total = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    vat_total = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    grand_total = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    returned_net = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    returned_vat = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    returned_total = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    posting = models.ForeignKey(Posting, null=True, blank=True, on_delete=models.PROTECT)
    posted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "فاتورة بيع"
        verbose_name_plural = "فواتير البيع"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["company", "kind", "status", "posting_date"]),
            models.Index(fields=["company", "posting_date"]),
            models.Index(fields=["company", "customer_name"]),
        ]

    def __str__(self):
        return self.doc_number or f"INV#{self.pk}"


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=18, decimal_places=4, default=1)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    tax_rate = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    item = models.ForeignKey("stock.Item", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="invoice_lines")
    warehouse = models.ForeignKey("stock.Warehouse", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="invoice_lines")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="invoice_lines")
    discount_percent = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    returned_qty = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        unique_together = [("invoice", "line_no")]
        ordering = ["line_no"]


class Payment(models.Model):
    KINDS = [("receipt", "سند قبض"), ("payment", "سند دفع")]
    STATUS = [("posted", "مرحّل"), ("cancelled", "ملغى")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payments")
    kind = models.CharField(max_length=10, choices=KINDS, default="receipt")
    doc_number = models.CharField(max_length=30, blank=True, default="")
    posting_date = models.DateField()
    party_name = models.CharField(max_length=200, blank=True, default="")
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    method = models.ForeignKey("ledger.PaymentMethod", null=True, blank=True,
                               on_delete=models.PROTECT, related_name="payments")
    invoice = models.ForeignKey(Invoice, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="payments")
    status = models.CharField(max_length=20, choices=STATUS, default="posted")
    posting = models.ForeignKey(Posting, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "سند"
        verbose_name_plural = "السندات"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["company", "posting_date"]),
            models.Index(fields=["company", "party_name"]),
        ]

    def __str__(self):
        return self.doc_number or f"PAY#{self.pk}"


class InvoiceTax(models.Model):
    """An extra tax line on an invoice (stamp duty, service charge, ...)."""
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="taxes")
    name = models.CharField(max_length=100)
    rate = models.DecimalField(max_digits=6, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    account = models.ForeignKey("accounts.Account", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+")

    class Meta:
        verbose_name = "ضريبة إضافية"
        verbose_name_plural = "ضرائب إضافية"
        ordering = ["id"]


class PaymentAllocation(models.Model):
    """How much of a receipt/payment settles which invoice."""
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="allocations")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="allocations")
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("payment", "invoice")]
        indexes = [models.Index(fields=["invoice"])]
        verbose_name = "تخصيص دفعة"
        verbose_name_plural = "تخصيصات الدفعات"


class BankStatement(models.Model):
    """A bank statement for one bank account, matched against the ledger."""
    STATUS = [("draft", "قيد التسوية"), ("reconciled", "مسوّى")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="bank_statements")
    bank_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="bank_statements")
    name = models.CharField(max_length=80, default="")
    period_start = models.DateField()
    period_end = models.DateField()
    opening_balance = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    closing_balance = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "كشف بنكي"
        verbose_name_plural = "كشوف بنكية"
        ordering = ["-period_end", "-id"]

    def __str__(self):
        return self.name or f"{self.bank_account_id} {self.period_end}"


class BankStatementLine(models.Model):
    """One line of a statement: positive amount = deposit, negative = withdrawal."""
    statement = models.ForeignKey(BankStatement, on_delete=models.CASCADE, related_name="lines")
    transaction_date = models.DateField()
    description = models.CharField(max_length=200, default="")
    reference = models.CharField(max_length=60, blank=True, default="")
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    matched_entry = models.OneToOneField(
        "ledger.GLEntry", null=True, blank=True, on_delete=models.SET_NULL, related_name="statement_line"
    )
    matched_at = models.DateTimeField(null=True, blank=True)
    is_excluded = models.BooleanField(default=False)
    exclude_reason = models.CharField(max_length=120, blank=True, default="")

    class Meta:
        verbose_name = "سطر كشف بنكي"
        verbose_name_plural = "سطور كشف بنكي"
        ordering = ["transaction_date", "id"]

class Budget(models.Model):
    """موازنة تقديرية لسطر: مركز تكلفة + حساب + فترة (الخطة §٢٫٩).

    القيود الملزمة من الخطة: مركز التكلفة إلزامي (بعد وجود الافتراضي)، والمبلغ
    أكبر من صفر. الموازنة ليست قيدًا محاسبيًا: لا تدخل الدفتر ولا تغيّر ربحًا،
    هي مقياس يُقارن به الفعلي في تقرير «مقارنة الموازنة».
    """
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="budgets")
    cost_center = models.ForeignKey(CostCenter, on_delete=models.PROTECT, related_name="budgets")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="budgets")
    period = models.ForeignKey("core.AccountingPeriod", on_delete=models.PROTECT, related_name="budgets")
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "موازنة"
        verbose_name_plural = "موازنات"
        ordering = ["period__start_date", "account__code"]
        unique_together = [("company", "cost_center", "account", "period")]
        constraints = [
            models.CheckConstraint(check=models.Q(amount__gt=0), name="budget_amount_positive"),
        ]

    def __str__(self):
        return f"{self.account_id} @ {self.cost_center_id}: {self.amount}"

class TaxTemplate(models.Model):
    """قالب ضريبة محفوظ: اسم ونسبة وحساب (الخطة §٢٫٩: company, name, rate, account, is_default).

    يُنسخ إلى الفاتورة وقت الإنشاء ولا يغيّر فاتورة قديمة: الفاتورة تحفظ نسبتها
    بنفسها، فتغيير القالب يسري على الجديد فقط.
    """
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="tax_templates")
    name = models.CharField(max_length=100)
    rate = models.DecimalField(max_digits=7, decimal_places=4)  # نسبة مئوية ٠–١٠٠
    account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="tax_templates")
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "قالب ضريبة"
        verbose_name_plural = "قوالب الضريبة"
        ordering = ["-is_default", "name"]
        unique_together = [("company", "name")]
        constraints = [
            models.CheckConstraint(
                check=models.Q(rate__gte=0) & models.Q(rate__lte=100), name="tax_rate_between_0_and_100",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.rate}%)"

    @property
    def fraction(self):
        """النسبة ككسر (14% ← 0.14) كما تتوقعها دالة الفاتورة."""
        return (self.rate / 100).quantize(__import__("decimal").Decimal("0.0001"))

class PaymentMethod(models.Model):
    """طريقة دفع: نقدي، بنك، محفظة، بطاقة، إنستاباي — ولكل طريقة حساب مقابل (الخطة §٢٫٩).

    السند يحمل طريقة الدفع، وترحيله يستخدم حساب الطريقة بدل الحساب الافتراضي،
    فتظهر التحصيلات موزّعة على القنوات في التقارير.
    """
    KINDS = [
        ("cash", "نقدي"),
        ("bank", "تحويل بنكي"),
        ("wallet", "محفظة إلكترونية"),
        ("card", "بطاقة"),
        ("instapay", "إنستاباي"),
    ]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payment_methods")
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=20, choices=KINDS, default="cash")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="payment_methods")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "طريقة دفع"
        verbose_name_plural = "طرق الدفع"
        ordering = ["kind", "name"]
        unique_together = [("company", "name")]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()})"

class SalesOrder(models.Model):
    """طلب عميل (أمر بيع): وعد بالتوريد قبل الفاتورة (الخطة §٢٫٩، الموجة الأولى).

    الطلب يجمع البنود والكميات المتفق عليها؛ التحويل لفاتورة ينسخ نفس البنود
    ويمنع تجاوز الكمية المطلوبة أو تحويل الطلب مرتين.
    """
    STATUS = [
        ("draft", "مسودة"),
        ("confirmed", "مؤكد"),
        ("converted", "محوَّل لفاتورة"),
        ("cancelled", "ملغى"),
    ]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_orders")
    doc_number = models.CharField(max_length=30, blank=True, default="")
    party = models.ForeignKey("parties.Party", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="sales_orders")
    customer_name = models.CharField(max_length=200, blank=True, default="")
    order_date = models.DateField()
    delivery_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    invoice = models.ForeignKey(Invoice, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="sales_orders")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="sales_orders")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "طلب عميل"
        verbose_name_plural = "طلبات العملاء"
        ordering = ["-id"]
        indexes = [models.Index(fields=["company", "status", "order_date"])]

    def __str__(self):
        return self.doc_number or f"SO#{self.pk}"

    @property
    def total(self):
        return sum((line.amount for line in self.lines.all()), 0)


class SalesOrderLine(models.Model):
    order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    description = models.CharField(max_length=300)
    item = models.ForeignKey("stock.Item", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="sales_order_lines")
    quantity = models.DecimalField(max_digits=18, decimal_places=4, default=1)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    invoiced_qty = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        unique_together = [("order", "line_no")]
        ordering = ["line_no"]

    @property
    def remaining_qty(self):
        return (self.quantity or 0) - (self.invoiced_qty or 0)

class SalesQuote(models.Model):
    """عرض سعر بصلاحية: وعد بسعر حتى تاريخ، ثم يُحوَّل لطلب عميل (الخطة §٢٫٩).

    العرض المنتهي الصلاحية يظهر «منتهي» ولا يُحوَّل — الفحص وقت العرض ووقت التحويل،
    لا يعتمد على مهمة مجدولة.
    """
    STATUS = [
        ("draft", "مسودة"),
        ("sent", "مُرسل"),
        ("expired", "منتهي الصلاحية"),
        ("converted", "محوَّل لطلب"),
        ("cancelled", "ملغى"),
    ]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_quotes")
    doc_number = models.CharField(max_length=30, blank=True, default="")
    party = models.ForeignKey("parties.Party", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="sales_quotes")
    customer_name = models.CharField(max_length=200, blank=True, default="")
    quote_date = models.DateField()
    valid_until = models.DateField()
    notes = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    order = models.ForeignKey(SalesOrder, null=True, blank=True, on_delete=models.PROTECT,
                              related_name="quotes")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "عرض سعر"
        verbose_name_plural = "عروض الأسعار"
        ordering = ["-id"]
        indexes = [models.Index(fields=["company", "status", "valid_until"])]

    def __str__(self):
        return self.doc_number or f"SQ#{self.pk}"

    @property
    def total(self):
        return sum((line.amount for line in self.lines.all()), 0)

    @property
    def is_expired(self):
        """منتهي إذا مرّ تاريخ الصلاحية ولم يُحوَّل ولم يُلغَ."""
        from datetime import date as _date

        return self.status in ("draft", "sent") and self.valid_until < _date.today()

    @property
    def display_status(self):
        return "منتهي الصلاحية" if self.is_expired else self.get_status_display()


class SalesQuoteLine(models.Model):
    quote = models.ForeignKey(SalesQuote, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    description = models.CharField(max_length=300)
    item = models.ForeignKey("stock.Item", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="quote_lines")
    quantity = models.DecimalField(max_digits=18, decimal_places=4, default=1)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        unique_together = [("quote", "line_no")]
        ordering = ["line_no"]

class PurchaseOrder(models.Model):
    """طلب شراء لمورد: اعتماد بعتبة قبل الإرسال (الخطة §٢٫٩، الموجة الأولى).

    طلب فوق عتبة سياسة الموافقة يبقى «بانتظار موافقة» ولا يُرسل للمورد حتى يُعتمد،
    والمعتمد لا يعتمد مستنده بنفسه (فصل المهام في apps/core/approvals.py).
    """
    STATUS = [
        ("draft", "مسودة"),
        ("pending", "بانتظار موافقة"),
        ("approved", "معتمد"),
        ("received", "مستلم"),
        ("cancelled", "ملغى"),
    ]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="purchase_orders")
    doc_number = models.CharField(max_length=30, blank=True, default="")
    party = models.ForeignKey("parties.Party", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="purchase_orders")
    supplier_name = models.CharField(max_length=200, blank=True, default="")
    order_date = models.DateField()
    expected_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="purchase_orders")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        verbose_name = "طلب شراء"
        verbose_name_plural = "طلبات الشراء"
        ordering = ["-id"]
        indexes = [models.Index(fields=["company", "status", "order_date"])]

    def __str__(self):
        return self.doc_number or f"PO#{self.pk}"

    @property
    def total(self):
        return sum((line.amount for line in self.lines.all()), 0)


class PurchaseOrderLine(models.Model):
    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    description = models.CharField(max_length=300)
    item = models.ForeignKey("stock.Item", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="purchase_order_lines")
    quantity = models.DecimalField(max_digits=18, decimal_places=4, default=1)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    received_qty = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        unique_together = [("order", "line_no")]
        ordering = ["line_no"]

    @property
    def remaining_qty(self):
        return (self.quantity or 0) - (self.received_qty or 0)


class FixedAsset(models.Model):
    """أصل ثابت بإهلاك شهري بالقسط الثابت (الخطة §٢٫٩، الموجة ٢)."""
    STATUS = [("active", "قيد الاستخدام"), ("fully_depreciated", "مُهلَّك بالكامل"),
              ("disposed", "مستبعد")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="fixed_assets")
    code = models.CharField(max_length=30, blank=True, default="")
    name = models.CharField(max_length=200)
    cost = models.DecimalField(max_digits=18, decimal_places=4)
    salvage_value = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    life_months = models.PositiveIntegerField(default=60)
    start_date = models.DateField()
    accumulated = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    status = models.CharField(max_length=20, choices=STATUS, default="active")
    asset_account = models.ForeignKey("accounts.Account", null=True, blank=True,
                                      on_delete=models.PROTECT, related_name="+")
    accumulated_account = models.ForeignKey("accounts.Account", null=True, blank=True,
                                            on_delete=models.PROTECT, related_name="+")
    depreciation_account = models.ForeignKey("accounts.Account", null=True, blank=True,
                                             on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.PROTECT)

    class Meta:
        verbose_name = "أصل ثابت"
        verbose_name_plural = "الأصول الثابتة"
        ordering = ["code", "id"]
        indexes = [models.Index(fields=["company", "status"])]

    def __str__(self):
        return f"{self.code or self.pk} — {self.name}"

    @property
    def depreciable_base(self):
        return (self.cost or 0) - (self.salvage_value or 0)

    @property
    def remaining(self):
        return self.depreciable_base - (self.accumulated or 0)

    @property
    def book_value(self):
        return (self.cost or 0) - (self.accumulated or 0)


class AssetDepreciation(models.Model):
    """إهلاك شهر واحد لأصل — قيد واحد لكل شهر، فلا إهلاك مزدوج."""
    asset = models.ForeignKey(FixedAsset, on_delete=models.CASCADE, related_name="depreciations")
    period = models.CharField(max_length=7)  # YYYY-MM
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    posting = models.ForeignKey(Posting, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "إهلاك"
        verbose_name_plural = "الإهلاك"
        unique_together = [("asset", "period")]
        ordering = ["asset_id", "period"]

    def __str__(self):
        return f"{self.asset_id} {self.period} {self.amount}"


class PosShift(models.Model):
    """وردية كاشير: تُفتح بعهدة نقدية وتُقفل بمطابقة الدرج (مهمة ٢٠ موجة ٢).

    الوردية لا تحمل أرقام مبيعاتها: هي تُجمع من ``PosSale`` المرتبطة بها، فتبقى
    المبيعات في الفواتير والسندات وحدها ولا رقم ثانٍ يُقارَن.
    """
    STATUS = [("open", "مفتوحة"), ("closed", "مقفلة")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="pos_shifts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT,
                             related_name="pos_shifts")
    status = models.CharField(max_length=10, choices=STATUS, default="open")
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    opening_cash = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    expected_cash = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    counted_cash = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    difference = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        verbose_name = "وردية نقطة بيع"
        verbose_name_plural = "ورديات نقطة البيع"
        ordering = ["-id"]
        indexes = [models.Index(fields=["company", "status"])]
        constraints = [
            models.UniqueConstraint(fields=["company", "user"], condition=models.Q(status="open"),
                                    name="one_open_pos_shift_per_user"),
        ]

    def __str__(self):
        return f"وردية #{self.pk} ({self.get_status_display()})"


class PosSale(models.Model):
    """فاتورة نقطة بيع: الوصل بين الوردية وفاتورة البيع وسند القبض (مهمة ٢٠ موجة ٢).

    ``amount`` = إجمالي الفاتورة، و``is_cash`` يقول هل دخلت الدرج، فيُحسب المتوقع
    في الوردية من السندات النقدية فقط.
    """
    shift = models.ForeignKey(PosShift, on_delete=models.CASCADE, related_name="sales")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="pos_sales")
    payment = models.ForeignKey(Payment, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="pos_sales")
    method = models.ForeignKey(PaymentMethod, null=True, blank=True, on_delete=models.PROTECT,
                               related_name="pos_sales")
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    tendered = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    change_given = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    is_cash = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "بيع نقطة بيع"
        verbose_name_plural = "مبيعات نقطة البيع"
        ordering = ["id"]
        indexes = [models.Index(fields=["shift", "is_cash"])]

    def __str__(self):
        return f"{self.invoice_id} @ {self.shift_id}"


class PaymentTerm(models.Model):
    """قالب جدول سداد: عدد الأقساط وأول استحقاق والفاصل (مهمة ٢١ موجة ٢).

    القالب لا يحمل مبالغ؛ يُستخدم لتوليد جدول على فاتورة، والجدول نفسه هو
    ``Installment`` الذي يحمل التواريخ والمبالغ.
    """
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payment_terms")
    name = models.CharField(max_length=80)
    installments_count = models.PositiveSmallIntegerField(default=3)
    first_due_days = models.PositiveSmallIntegerField(default=0)
    interval_days = models.PositiveSmallIntegerField(default=30)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "قالب جدول سداد"
        verbose_name_plural = "قوالب جداول السداد"
        ordering = ["name"]
        unique_together = [("company", "name")]
        constraints = [
            models.CheckConstraint(check=models.Q(installments_count__gte=1),
                                   name="payment_term_count_positive"),
        ]

    def __str__(self):
        return f"{self.name} ({self.installments_count})"


class Installment(models.Model):
    """قسط على فاتورة: تاريخ استحقاق ومبلغ. المدفوع يُستنتج من تسويات الفاتورة.

    لا يُخزَّن «مدفوع» هنا: المدفوع = ما سُدِّد على الفاتورة موزّعًا على الأقساط
    بالترتيب، فتبقى السندات وحدها مصدر الحقيقة ولا رقم ثانٍ يتعارض معها.
    """
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="installments")
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="installments")
    sequence = models.PositiveSmallIntegerField()
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "قسط"
        verbose_name_plural = "أقساط"
        ordering = ["invoice_id", "sequence"]
        unique_together = [("invoice", "sequence")]
        indexes = [models.Index(fields=["company", "due_date"])]

    def __str__(self):
        return f"{self.invoice_id}/{self.sequence} @ {self.due_date}"


class RecurringInvoice(models.Model):
    """فاتورة متكررة: قالب يُصدر فاتورة دورية تلقائيًا (مهمة ٢٢ موجة ٢).

    القالب يحفظ بيانات العميل والبنود فقط؛ الفاتورة الناتجة فاتورة عادية كاملة
    (بنودها وتواريخها ونسبتها الضريبية من وقت الإصدار)، فلا توجد فاتورة «نصف»
    في الدفتر. ``next_run_date`` هو الموعد القادم، ويتقدّم بعد كل إصدار.
    """
    FREQUENCIES = [("weekly", "أسبوعية"), ("monthly", "شهرية"), ("quarterly", "ربع سنوية")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recurring_invoices")
    name = models.CharField(max_length=120)
    customer_name = models.CharField(max_length=200)
    party = models.ForeignKey("parties.Party", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="recurring_invoices")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="recurring_invoices")
    tax_template = models.ForeignKey("ledger.TaxTemplate", null=True, blank=True,
                                     on_delete=models.PROTECT, related_name="recurring_invoices")
    frequency = models.CharField(max_length=12, choices=FREQUENCIES, default="monthly")
    start_date = models.DateField()
    next_run_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    auto_post = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    last_run_date = models.DateField(null=True, blank=True)
    created_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT,
                                   related_name="recurring_invoices")

    class Meta:
        verbose_name = "فاتورة متكررة"
        verbose_name_plural = "فواتير متكررة"
        ordering = ["next_run_date", "id"]
        indexes = [models.Index(fields=["company", "is_active", "next_run_date"])]

    def __str__(self):
        return f"{self.name} ({self.get_frequency_display()})"


class RecurringLine(models.Model):
    """بند في قالب فاتورة متكررة: يُنسخ إلى الفاتورة عند كل إصدار."""
    recurring = models.ForeignKey(RecurringInvoice, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=18, decimal_places=4, default=1)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    item = models.ForeignKey("stock.Item", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="recurring_lines")
    warehouse = models.ForeignKey("stock.Warehouse", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="recurring_lines")

    class Meta:
        verbose_name = "بند فاتورة متكررة"
        verbose_name_plural = "بنود فواتير متكررة"
        ordering = ["line_no"]
        unique_together = [("recurring", "line_no")]


class CompanyBrand(models.Model):
    """هوية الطباعة: الشعار وبيانات الترويسة (مهمة ٢٣ موجة ٢).

    الشعار ملف واحد للمنشأة، فتغييره يظهر في كل القوالب (فاتورة/عرض/كشف) لأنه
    يُقرأ من هنا لا من كل قالب. الحرف الأول بديل حين لا شعار.
    """
    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="brand")
    logo = models.FileField(upload_to="brand/", blank=True, default="")
    accent = models.CharField(max_length=7, blank=True, default="")
    address = models.CharField(max_length=200, blank=True, default="")
    phone = models.CharField(max_length=40, blank=True, default="")
    tax_number = models.CharField(max_length=60, blank=True, default="")
    footer_note = models.CharField(max_length=200, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "هوية الطباعة"
        verbose_name_plural = "هوية الطباعة"

    def __str__(self):
        return f"هوية {self.company_id}"

    @property
    def monogram(self):
        return (self.company.name_ar or "؟")[:1]


class PrintTemplate(models.Model):
    """قالب طباعة لمستند: اسم وملاحظات ترويسة وتذييل ولون (مهمة ٢٣ موجة ٢).

    القالب لا ينسخ الشعار: يقرأ هوية المنشأة وقت الطباعة، فتغيير الشعار يسري
    على كل القوالب بلا إعادة حفظ.
    """
    DOC_TYPES = [("invoice", "فاتورة"), ("quote", "عرض سعر"), ("statement", "كشف حساب")]
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="print_templates")
    doc_type = models.CharField(max_length=12, choices=DOC_TYPES, default="invoice")
    name = models.CharField(max_length=80)
    header_note = models.CharField(max_length=200, blank=True, default="")
    footer_note = models.CharField(max_length=200, blank=True, default="")
    accent = models.CharField(max_length=7, blank=True, default="")
    show_logo = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "قالب طباعة"
        verbose_name_plural = "قوالب طباعة"
        ordering = ["doc_type", "name"]
        unique_together = [("company", "doc_type", "name")]

    def __str__(self):
        return f"{self.name} ({self.get_doc_type_display()})"

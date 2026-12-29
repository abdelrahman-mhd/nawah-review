"""Items, warehouses and the append-only stock ledger (V3.2 §5.5).

Provenance: original code. Valuation is moving weighted average; the stock
ledger is append-only exactly like the general ledger.
"""
from django.conf import settings
from django.db import models

from apps.core.models import Company


class Warehouse(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="warehouses")
    name = models.CharField(max_length=100)
    is_default = models.BooleanField(default=False)

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class ItemGroup(models.Model):
    """تصنيف صنف شجري: أب واحد لكل تصنيف، والتصفية تشمل الأبناء."""
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="item_groups")
    name = models.CharField(max_length=120)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                               related_name="children")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "تصنيف أصناف"
        verbose_name_plural = "تصنيفات الأصناف"
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class UomFactor(models.Model):
    """وحدة شراء/بيع للصنف ومعامل تحويلها إلى وحدة الأساس."""
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="uom_factors")
    item = models.ForeignKey("stock.Item", on_delete=models.CASCADE, related_name="uom_factors")
    name = models.CharField(max_length=20)
    factor = models.DecimalField(max_digits=18, decimal_places=4)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "وحدة قياس"
        verbose_name_plural = "وحدات القياس"
        unique_together = [("item", "name")]
        ordering = ["item_id", "name"]
        constraints = [
            models.CheckConstraint(check=models.Q(factor__gt=0), name="uom_factor_positive"),
        ]

    def __str__(self):
        return f"{self.name} × {self.factor}"


class Item(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="items")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    uom = models.CharField(max_length=20, default="وحدة")
    group = models.ForeignKey(ItemGroup, null=True, blank=True, on_delete=models.PROTECT,
                              related_name="items")
    is_stock_item = models.BooleanField(default=True)
    reorder_level = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    reorder_qty = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    valuation_rate = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    qty_on_hand = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    stock_value = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class StockLedgerEntry(models.Model):
    """One movement. qty_after / value_after make the last row self-describing."""
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="stock_entries")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="movements")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="movements")
    posting_date = models.DateField()
    qty_change = models.DecimalField(max_digits=18, decimal_places=4)
    qty_after = models.DecimalField(max_digits=18, decimal_places=4)
    rate = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    value_change = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    value_after = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    voucher_type = models.CharField(max_length=40, blank=True, default="")
    voucher_id = models.CharField(max_length=64, blank=True, default="")
    remarks = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["posting_date", "id"]
        verbose_name = "حركة مخزون"
        verbose_name_plural = "حركات المخزون"


class StockReceipt(models.Model):
    """مستند استلام بضاعة: يزيد المخزون ويفتح التزامًا في «بضاعة مستلمة لم تُفوتر»."""
    STATUS = [("draft", "مسودة"), ("posted", "مستلم"), ("invoiced", "مفوتر")]
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="stock_receipts")
    doc_number = models.CharField(max_length=30, blank=True, default="")
    receipt_date = models.DateField()
    supplier_name = models.CharField(max_length=200, blank=True, default="")
    party = models.ForeignKey("parties.Party", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="stock_receipts")
    purchase_order = models.ForeignKey("ledger.PurchaseOrder", null=True, blank=True,
                                       on_delete=models.PROTECT, related_name="receipts")
    cost_center = models.ForeignKey("ledger.CostCenter", null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="stock_receipts")
    notes = models.CharField(max_length=300, blank=True, default="")
    total = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    status = models.CharField(max_length=12, choices=STATUS, default="draft")
    posting = models.ForeignKey("ledger.Posting", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="stock_receipts")
    invoice_number = models.CharField(max_length=60, blank=True, default="")
    invoice_date = models.DateField(null=True, blank=True)
    vat_amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    invoice_posting = models.ForeignKey("ledger.Posting", null=True, blank=True,
                                        on_delete=models.PROTECT, related_name="+")
    posted_at = models.DateTimeField(null=True, blank=True)
    invoiced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.PROTECT)

    class Meta:
        verbose_name = "استلام بضاعة"
        verbose_name_plural = "استلام البضاعة"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["company", "status", "receipt_date"]),
            models.Index(fields=["company", "receipt_date"]),
        ]

    def __str__(self):
        return self.doc_number or f"GRN-{self.pk}"

    @property
    def total_with_vat(self):
        return (self.total or 0) + (self.vat_amount or 0)


class StockReceiptLine(models.Model):
    receipt = models.ForeignKey(StockReceipt, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="receipt_lines")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="receipt_lines")
    qty = models.DecimalField(max_digits=18, decimal_places=4)
    rate = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    uom = models.CharField(max_length=20, blank=True, default="")
    entered_qty = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        unique_together = [("receipt", "line_no")]
        ordering = ["line_no"]

    def __str__(self):
        return f"{self.receipt_id}/{self.line_no}"


class ItemAttribute(models.Model):
    """خاصية صنف (مقاس، لون) تُستخدم في تسمية المتغيرات."""
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="item_attributes")
    name = models.CharField(max_length=60)

    class Meta:
        verbose_name = "خاصية صنف"
        verbose_name_plural = "خصائص الأصناف"
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class ItemVariant(models.Model):
    """متغير صنف يحمل رصيده بنفسه: «قميص — L» صنف كامل له مخزونه ودفتره."""
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="item_variants")
    template = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="variants")
    label = models.CharField(max_length=120)
    attributes = models.CharField(max_length=200, blank=True, default="")
    item = models.OneToOneField(Item, on_delete=models.PROTECT, related_name="variant")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "متغير صنف"
        verbose_name_plural = "متغيرات الأصناف"
        unique_together = [("template", "label")]
        ordering = ["template_id", "label"]

    def __str__(self):
        return f"{self.template.name} — {self.label}"

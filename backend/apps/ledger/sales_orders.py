"""طلبات العملاء: إنشاء، تأكيد، وتحويل لفاتورة بلا تجاوز (الخطة §٢٫٩).

معيار الإنجاز: «طلب بـ٣ بنود يُحوَّل لفاتورة بنفس البنود، ويُمنع التجاوز».
التحويل ينسخ البنود إلى فاتورة مسودة عبر نفس دالة الفواتير، ويسجّل الكميات
المفوترة على سطور الطلب، فلا يمكن تحويل الطلب مرتين ولا تجاوز الكمية.
"""
from decimal import Decimal

from django.db import transaction

from apps.core.models import NumberSequence
from apps.ledger.invoicing import create_invoice
from apps.ledger.models import SalesOrder
from apps.ledger.services import PostingError


def _next_number(company, order_date):
    sequence, _ = NumberSequence.objects.get_or_create(
        company=company, doc_type="sales_order", fiscal_year=str(order_date.year),
        defaults={"prefix": "SO-"},
    )
    return sequence.take()


def create_order(company, *, customer_name, order_date, lines, party=None, delivery_date=None,
                 notes="", cost_center=None, actor=None):
    """طلب جديد بحالة مسودة. السطور: description/quantity/unit_price/item."""
    if not lines:
        raise PostingError("EMPTY_ORDER", "طلب العميل بلا بنود.")
    with transaction.atomic():
        order = SalesOrder.objects.create(
            company=company, customer_name=(customer_name or "").strip() or getattr(party, "name", ""),
            party=party, order_date=order_date, delivery_date=delivery_date, notes=notes or "",
            cost_center=cost_center, created_by=actor if getattr(actor, "pk", None) else None,
        )
        order.doc_number = _next_number(company, order_date)
        order.save(update_fields=["doc_number"])
        for index, line in enumerate(lines, start=1):
            quantity = Decimal(str(line.get("quantity") or 0))
            price = Decimal(str(line.get("unit_price") or 0))
            if quantity <= 0:
                raise PostingError("INVALID_QUANTITY", f"السطر {index}: الكمية يجب أن تكون أكبر من صفر.")
            order.lines.create(
                line_no=index, description=(line.get("description") or "بند")[:300],
                item=line.get("item"), quantity=quantity, unit_price=price,
                amount=(quantity * price).quantize(Decimal("0.0001")),
            )
    return order


def confirm_order(order):
    """تأكيد الطلب: من مسودة إلى مؤكد."""
    if order.status != "draft":
        raise PostingError("ORDER_NOT_DRAFT", "لا يمكن تأكيد طلب ليس في حالة مسودة.")
    order.status = "confirmed"
    order.save(update_fields=["status"])
    return order


def convert_to_invoice(order, *, actor=None, tax_rate=None):
    """تحويل الطلب لفاتورة مسودة بنفس بنوده، مع منع التجاوز والتحويل المزدوج."""
    if order.status not in ("draft", "confirmed"):
        raise PostingError("ORDER_ALREADY_CONVERTED", "هذا الطلب حُوِّل لفاتورة بالفعل أو ملغى.")
    lines = list(order.lines.order_by("line_no"))
    if not lines:
        raise PostingError("EMPTY_ORDER", "الطلب بلا بنود.")
    for line in lines:
        if line.remaining_qty <= 0:
            raise PostingError(
                "ORDER_LINE_ALREADY_INVOICED",
                f"السطر {line.line_no}: الكمية المطلوبة مفوترة بالكامل بالفعل.",
            )
    with transaction.atomic():
        invoice = create_invoice(
            order.company,
            customer_name=order.customer_name,
            posting_date=order.order_date,
            lines=[
                {
                    "description": line.description,
                    "quantity": line.remaining_qty,
                    "unit_price": line.unit_price,
                    "item": line.item,
                }
                for line in lines
            ],
            party=order.party, cost_center=order.cost_center, tax_rate=tax_rate, actor=actor,
        )
        for line in lines:
            line.invoiced_qty = (line.invoiced_qty or Decimal("0")) + line.remaining_qty
            line.save(update_fields=["invoiced_qty"])
        order.status = "converted"
        order.invoice = invoice
        order.save(update_fields=["status", "invoice"])
    return invoice

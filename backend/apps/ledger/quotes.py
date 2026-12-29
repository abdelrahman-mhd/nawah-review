"""عروض الأسعار: إنشاء بصلاحية، ثم تحويل لطلب عميل بلا تجاوز (الخطة §٢٫٩).

معيار الإنجاز: «عرض منتهي الصلاحية يظهر منتهي ولا يُحوَّل».
"""
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from apps.core.models import NumberSequence
from apps.ledger.models import SalesQuote
from apps.ledger.sales_orders import create_order
from apps.ledger.services import PostingError

DEFAULT_VALIDITY_DAYS = 14


def _next_number(company, quote_date):
    sequence, _ = NumberSequence.objects.get_or_create(
        company=company, doc_type="sales_quote", fiscal_year=str(quote_date.year),
        defaults={"prefix": "SQ-"},
    )
    return sequence.take()


def create_quote(company, *, customer_name, quote_date, lines, party=None, valid_until=None,
                 notes="", actor=None):
    """عرض سعر جديد. الصلاحية الافتراضية ١٤ يومًا إن لم تُحدَّد."""
    if not lines:
        raise PostingError("EMPTY_QUOTE", "عرض السعر بلا بنود.")
    valid_until = valid_until or (quote_date + timedelta(days=DEFAULT_VALIDITY_DAYS))
    if valid_until < quote_date:
        raise PostingError("INVALID_VALIDITY", "تاريخ انتهاء الصلاحية قبل تاريخ العرض.")
    with transaction.atomic():
        quote = SalesQuote.objects.create(
            company=company, customer_name=(customer_name or "").strip() or getattr(party, "name", ""),
            party=party, quote_date=quote_date, valid_until=valid_until, notes=notes or "",
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        quote.doc_number = _next_number(company, quote_date)
        quote.save(update_fields=["doc_number"])
        for index, line in enumerate(lines, start=1):
            quantity = Decimal(str(line.get("quantity") or 0))
            price = Decimal(str(line.get("unit_price") or 0))
            if quantity <= 0:
                raise PostingError("INVALID_QUANTITY", f"السطر {index}: الكمية يجب أن تكون أكبر من صفر.")
            quote.lines.create(
                line_no=index, description=(line.get("description") or "بند")[:300],
                item=line.get("item"), quantity=quantity, unit_price=price,
                amount=(quantity * price).quantize(Decimal("0.0001")),
            )
    return quote


def convert_to_order(quote, *, actor=None):
    """تحويل العرض لطلب عميل بنفس البنود — مرفوض لو منتهي الصلاحية أو محوَّل."""
    if quote.status == "converted":
        raise PostingError("QUOTE_ALREADY_CONVERTED", "هذا العرض حُوِّل لطلب بالفعل.")
    if quote.status == "cancelled":
        raise PostingError("QUOTE_CANCELLED", "هذا العرض ملغى.")
    if quote.is_expired:
        quote.status = "expired"
        quote.save(update_fields=["status"])
        raise PostingError(
            "QUOTE_EXPIRED",
            f"عرض السعر {quote.doc_number} منتهي الصلاحية منذ {quote.valid_until:%d/%m/%Y} — "
            "أصدر عرضًا جديدًا بالسعر الحالي.",
        )
    lines = list(quote.lines.order_by("line_no"))
    if not lines:
        raise PostingError("EMPTY_QUOTE", "العرض بلا بنود.")
    with transaction.atomic():
        order = create_order(
            quote.company, customer_name=quote.customer_name, order_date=date.today(),
            lines=[{"description": line.description, "quantity": line.quantity,
                    "unit_price": line.unit_price, "item": line.item} for line in lines],
            party=quote.party, notes=quote.notes, actor=actor,
        )
        quote.status = "converted"
        quote.order = order
        quote.save(update_fields=["status", "order"])
    return order


def mark_expired_quotes(company):
    """تحديث الحالة المخزَّنة للعروض المنتهية (العرض يحسبها بنفسه أيضًا)."""
    today = date.today()
    return (SalesQuote.objects.filter(company=company, status__in=("draft", "sent"),
                                      valid_until__lt=today)
            .update(status="expired"))

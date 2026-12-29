"""حد إعادة الطلب وتقرير «أصناف هتنقص» (الخطة §٢٫٩، الموجة ١).

معيار الإنجاز: «صنف نزل تحت الحد يظهر في التقرير في نفس اليوم» — التقرير يُحسب من
الرصيد اللحظي (`Item.qty_on_hand`) الذي يُحدّثه دفتر المخزون، فلا يحتاج مهمة ليلية.
"""
from decimal import Decimal

from apps.ledger.services import PostingError
from apps.stock.models import Item

QUANT = Decimal("0.0001")


def _decimal(value, code, message):
    try:
        return Decimal(str(value or 0))
    except Exception:  # noqa: BLE001 - أي نص غير رقمي يعطي رسالة عربية واحدة
        raise PostingError(code, message) from None


def set_level(item, *, level, qty=0):
    """تحديد حد إعادة الطلب وكمية إعادة الطلب المقترحة للصنف."""
    level = _decimal(level, "INVALID_LEVEL", "حد إعادة الطلب ليس رقمًا صحيحًا.")
    qty = _decimal(qty, "INVALID_QTY", "كمية إعادة الطلب ليست رقمًا صحيحًا.")
    if level < 0 or qty < 0:
        raise PostingError("INVALID_LEVEL", "حد إعادة الطلب والكمية لا يكونان سالبين.")
    item.reorder_level = level.quantize(QUANT)
    item.reorder_qty = qty.quantize(QUANT)
    item.save(update_fields=["reorder_level", "reorder_qty"])
    return item


def below_level(company):
    """الأصناف التي وصل رصيدها إلى حدها أو تحته، مع النقص والمقترح."""
    rows = []
    items = (Item.objects.filter(company=company, is_stock_item=True, reorder_level__gt=0)
             .select_related("group").order_by("code"))
    for item in items:
        on_hand = Decimal(item.qty_on_hand or 0)
        level = Decimal(item.reorder_level or 0)
        if on_hand > level:
            continue
        deficit = (level - on_hand).quantize(QUANT)
        suggested = Decimal(item.reorder_qty or 0) or deficit
        rows.append({"item": item, "on_hand": on_hand, "level": level, "deficit": deficit,
                     "suggested": suggested.quantize(QUANT)})
    return rows


def summary(company):
    rows = below_level(company)
    return {"rows": rows, "count": len(rows),
            "total_value": sum((row["suggested"] * Decimal(row["item"].valuation_rate or 0)
                                for row in rows), Decimal("0")).quantize(QUANT)}

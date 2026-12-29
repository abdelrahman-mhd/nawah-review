"""وحدات القياس والتحويل (الخطة §٢٫٩، الموجة ١).

معيار الإنجاز: «شراء بالكرتونة وبيع بالقطعة بنفس الرصيد الصحيح».
وحدة الأساس هي `Item.uom`، وكل وحدة إضافية لها معامل تحويل إليها.
"""
from decimal import Decimal

from apps.ledger.services import PostingError
from apps.stock.models import UomFactor

QUANT = Decimal("0.0001")


def _decimal(value, code="INVALID_FACTOR", message="معامل التحويل ليس رقمًا صحيحًا."):
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001 - أي نص غير رقمي يعطي نفس الرسالة العربية
        raise PostingError(code, message) from None


def add_factor(item, *, name, factor):
    """تعريف وحدة جديدة للصنف، مثل «كرتونة = ١٢ قطعة»."""
    name = " ".join((name or "").split())
    if not name:
        raise PostingError("UOM_NAME_REQUIRED", "اسم الوحدة مطلوب.")
    if name == (item.uom or ""):
        raise PostingError("UOM_IS_BASE", f"«{name}» هي وحدة الأساس للصنف أصلًا.")
    factor = _decimal(factor, "INVALID_FACTOR", "معامل التحويل ليس رقمًا صحيحًا.")
    if factor <= 0:
        raise PostingError("INVALID_FACTOR", "معامل التحويل يجب أن يكون أكبر من صفر.")
    if UomFactor.objects.filter(item=item, name=name).exists():
        raise PostingError("UOM_NAME_TAKEN", f"الوحدة «{name}» معرّفة بالفعل لهذا الصنف.")
    return UomFactor.objects.create(company_id=item.company_id, item=item, name=name,
                                    factor=factor)


def factors_for(item):
    return {f.name: f.factor for f in UomFactor.objects.filter(item=item)}


def unit_factor(item, uom_name):
    """معامل الوحدة إلى وحدة الأساس؛ الوحدة الفارغة أو وحدة الأساس = ١."""
    name = (uom_name or "").strip()
    if not name or name == (item.uom or ""):
        return Decimal("1")
    factor = UomFactor.objects.filter(item=item, name=name).values_list("factor", flat=True).first()
    if factor is None:
        raise PostingError(
            "UOM_NOT_DEFINED",
            f"الوحدة «{name}» غير معرّفة للصنف «{item.name}»؛ أضفها في إعدادات وحدات القياس.",
        )
    return factor


def to_base(item, uom_name, qty):
    """تحويل كمية بوحدة ما إلى وحدة الأساس."""
    return (_decimal(qty, "INVALID_QTY", "الكمية ليست رقمًا صحيحًا.")
            * unit_factor(item, uom_name)).quantize(QUANT)


def from_base(item, uom_name, qty):
    """عرض كمية وحدة الأساس بوحدة أكبر (للعرض في الشاشات)."""
    qty = _decimal(qty, "INVALID_QTY", "الكمية ليست رقمًا صحيحًا.")
    factor = unit_factor(item, uom_name)
    if factor == 0:
        raise PostingError("INVALID_FACTOR", "معامل التحويل لا يكون صفرًا.")
    return (qty / factor).quantize(QUANT)


def units_of(item):
    """قائمة (اسم الوحدة، المعامل) لوحدة الأساس ثم الوحدات المعرّفة."""
    base = [(item.uom or "وحدة", Decimal("1"))]
    extra = sorted(UomFactor.objects.filter(item=item), key=lambda f: f.name)
    return base + [(f.name, f.factor) for f in extra]


def units_by_item(company):
    """{item_id: [(اسم، معامل), ...]} لشاشات العرض والاختيار."""
    from apps.stock.models import Item

    result = {}
    for item in Item.objects.filter(company=company):
        result[item.id] = units_of(item)
    return result


def convert_line(item, *, qty, rate, uom=""):
    """سطر مُدخل بوحدة (كرتونة) إلى كمية وسعر بوحدة الأساس (قطعة)."""
    entered = _decimal(qty, "INVALID_QTY", "الكمية ليست رقمًا صحيحًا.")
    price = _decimal(rate, "INVALID_RATE", "السعر ليس رقمًا صحيحًا.")
    name = (uom or "").strip() or (item.uom or "")
    factor = unit_factor(item, name)
    base_qty = (entered * factor).quantize(QUANT)
    base_rate = (price / factor).quantize(QUANT) if factor else price
    return {"uom": name, "entered_qty": entered.quantize(QUANT), "qty": base_qty,
            "rate": base_rate, "factor": factor}

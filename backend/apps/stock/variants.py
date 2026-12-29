"""متغيرات الأصناف: مقاس/لون (الخطة §٢٫٩، الموجة ٢).

معيار الإنجاز: «صنف بمقاسين له رصيدان منفصلان وفاتورة واحدة».
كل متغير صنف كامل (`Item`) مربوط بقالبه، فيحمل رصيده وقيمته وحركته بنفسه،
والفاتورة الواحدة تقدر تحمل سطرين لمتغيرين مختلفين.
"""
from django.db import transaction

from apps.ledger.services import PostingError
from apps.stock.models import Item, ItemAttribute, ItemVariant


def add_attribute(company, *, name):
    name = " ".join((name or "").split())
    if not name:
        raise PostingError("ATTRIBUTE_NAME_REQUIRED", "اسم الخاصية مطلوب.")
    attribute, _ = ItemAttribute.objects.get_or_create(company=company, name=name)
    return attribute


def _variant_code(template, label, index):
    base = (template.code or f"ITM{template.pk}").strip()
    return f"{base}-{index}"[:40]


def create_variant(template, *, label, attributes=""):
    """إنشاء متغير لقالب صنف، بصنف مستقل يحمل رصيده."""
    label = " ".join((label or "").split())
    if not label:
        raise PostingError("VARIANT_LABEL_REQUIRED", "اسم المتغير مطلوب (مثل L أو أحمر).")
    if template.variants.filter(label=label).exists():
        raise PostingError("VARIANT_LABEL_TAKEN",
                           f"المتغير «{label}» موجود بالفعل للصنف «{template.name}».")
    index = template.variants.count() + 1
    with transaction.atomic():
        item = Item.objects.create(
            company_id=template.company_id,
            code=_variant_code(template, label, index),
            name=f"{template.name} — {label}"[:200],
            uom=template.uom, group=template.group, is_stock_item=template.is_stock_item,
        )
        variant = ItemVariant.objects.create(company_id=template.company_id, template=template,
                                            label=label, attributes=(attributes or "")[:200],
                                            item=item)
    return variant


def variants_of(template):
    return ItemVariant.objects.filter(template=template).select_related("item").order_by("label")


def variant_summary(company):
    """{template_id: [متغيرات مع أرصدتها]} لعرض الشاشة."""
    rows = {}
    for variant in (ItemVariant.objects.filter(company=company)
                    .select_related("template", "item").order_by("template__code", "label")):
        rows.setdefault(variant.template_id, []).append(variant)
    return rows


def template_candidates(company):
    """الأصناف التي يمكن أن تكون قوالب: غير متغيرة نفسها."""
    return (Item.objects.filter(company=company, variant__isnull=True)
            .select_related("group").order_by("code"))

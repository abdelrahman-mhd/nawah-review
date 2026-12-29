"""تصنيفات الأصناف الشجرية (الخطة §٢٫٩، الموجة ١).

معيار الإنجاز: «تصفية المخزون بالتصنيف تعمل» — والتصفية تشمل أبناء التصنيف،
فاختيار «مواد خام» يعرض أصناف «مواد خام › ورق» أيضًا.
"""
from django.db import transaction

from apps.ledger.services import PostingError
from apps.stock.models import ItemGroup


def _clean_name(name):
    return " ".join((name or "").split())


def create_group(company, *, name, parent=None):
    name = _clean_name(name)
    if not name:
        raise PostingError("GROUP_NAME_REQUIRED", "اسم التصنيف مطلوب.")
    if parent is not None and parent.company_id != company.id:
        raise PostingError("GROUP_OTHER_COMPANY", "التصنيف الأب لا يخص هذه المنشأة.")
    if ItemGroup.objects.filter(company=company, name=name).exists():
        raise PostingError("GROUP_NAME_TAKEN", f"يوجد تصنيف بنفس الاسم: «{name}».")
    with transaction.atomic():
        return ItemGroup.objects.create(company=company, name=name, parent=parent)


def set_parent(group, parent):
    """نقل تصنيف تحت أب آخر، مع منع أن يصبح التصنيف أبًا لنفسه أو لدورة."""
    if parent is not None and parent.company_id != group.company_id:
        raise PostingError("GROUP_OTHER_COMPANY", "التصنيف الأب لا يخص هذه المنشأة.")
    if parent is not None:
        if parent.pk == group.pk:
            raise PostingError("GROUP_CYCLE", "لا يمكن أن يكون التصنيف أبًا لنفسه.")
        if parent.pk in descendant_ids(group):
            raise PostingError("GROUP_CYCLE", "لا يمكن نقل تصنيف تحت أحد أبنائه.")
    group.parent = parent
    group.save(update_fields=["parent"])
    return group


def children_of(group):
    return ItemGroup.objects.filter(company_id=group.company_id, parent=group).order_by("name")


def descendant_ids(group):
    """التصنيف نفسه وكل أبنائه وأحفادهم."""
    if group is None:
        return []
    found, frontier = [], [group.pk]
    while frontier:
        found.extend(frontier)
        frontier = list(ItemGroup.objects.filter(company_id=group.company_id,
                                                 parent_id__in=frontier)
                        .values_list("pk", flat=True))
    return found


def tree(company):
    """قائمة مسطّحة (تصنيف، عمق) بترتيب أبجدي داخل كل أب — جاهزة للقوائم المنسدلة."""
    groups = list(ItemGroup.objects.filter(company=company).order_by("name"))
    by_parent = {}
    for group in groups:
        by_parent.setdefault(group.parent_id, []).append(group)
    flat = []

    def walk(parent_id, depth):
        for group in by_parent.get(parent_id, []):
            flat.append((group, depth))
            walk(group.pk, depth + 1)

    walk(None, 0)
    return flat


def set_item_group(item, group):
    if group is not None and group.company_id != item.company_id:
        raise PostingError("GROUP_OTHER_COMPANY", "التصنيف لا يخص منشأة الصنف.")
    item.group = group
    item.save(update_fields=["group"])
    return item


def filter_items(items, *, group_id=None, company=None):
    """تصفية أصناف: رقم تصنيف (مع أبنائه)، أو "none" لما بلا تصنيف."""
    from apps.stock.models import Item

    if not group_id:
        return items
    if group_id == "none":
        return items.filter(group__isnull=True)
    group = ItemGroup.objects.filter(company=company, pk=group_id).first()
    if group is None:
        raise PostingError("GROUP_NOT_FOUND", "تصنيف غير معروف في هذه المنشأة.")
    return items.filter(group_id__in=descendant_ids(group))

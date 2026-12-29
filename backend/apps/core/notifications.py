"""تنبيهات داخلية على الأحداث (الخطة §٢٫٩، الموجة ١).

معيار الإنجاز: «التنبيه يظهر في الجرس وله رابط للمستند».
التنبيه يُكتب مرة واحدة لكل (نوع + رابط) ما دام غير مقروء، فلا يزحم الجرس بتكرار
نفس الحدث في كل فتح صفحة.
"""
from django.db.models import Q

from apps.core.models import Notification


def notify(company, *, title, body="", url="", kind="other", user=None):
    """إنشاء تنبيه، مع تجاهل تكرار نفس الحدث غير المقروء."""
    if not title:
        return None
    existing = Notification.objects.filter(company=company, kind=kind, title=title[:200],
                                           url=(url or "")[:300], is_read=False).first()
    if existing is not None:
        return existing
    return Notification.objects.create(company=company, user=user, kind=kind,
                                       title=title[:200], body=(body or "")[:300],
                                       url=(url or "")[:300])


def unread_count(company, user=None):
    if company is None:
        return 0
    rows = Notification.objects.filter(company=company, is_read=False)
    if user is not None and getattr(user, "pk", None):
        rows = rows.filter(Q(user__isnull=True) | Q(user=user))
    return rows.count()


def latest(company, *, limit=20, only_unread=False):
    if company is None:
        return []
    rows = Notification.objects.filter(company=company)
    if only_unread:
        rows = rows.filter(is_read=False)
    return list(rows.order_by("-id")[:limit])


def mark_all_read(company):
    return Notification.objects.filter(company=company, is_read=False).update(is_read=True)


def check_reorder_levels(company):
    """تنبيه «صنف ناقص» لكل صنف وصل حده أو نزل تحته."""
    from apps.stock.reorder import below_level

    created = 0
    for row in below_level(company):
        item = row["item"]
        notify(company, kind="reorder",
               title=f"«{item.name}» وصل حد إعادة الطلب",
               body=f"الرصيد {row['on_hand']} {item.uom} والحد {row['level']} — "
                    f"المقترح للشراء {row['suggested']}",
               url="/reports/reorder/")
        created += 1
    return created

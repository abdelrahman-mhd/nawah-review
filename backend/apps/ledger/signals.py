"""ضمانة مركز التكلفة الافتراضي عند إنشاء أي منشأة (الخطة §٢٫٨).

كل منشأة لها مركز افتراضي واحد، يُنشأ معها، فيُملأ أي سطر دفتر بلا مركز بدلًا
من أن يبقى بلا بُعد. الإشارة تغطي كل مسارات إنشاء المنشآت (التسجيل، البذور،
الاختبارات) بدل تكرار السطر في كل مسار.
"""
from django.db.models.signals import post_save
from django.dispatch import receiver

DEFAULT_CENTER_NAME = "المركز العام"


@receiver(post_save, sender="core.Company")
def ensure_default_cost_center(sender, instance, created, **kwargs):
    if not created:
        return
    from apps.ledger.models import CostCenter

    center, _ = CostCenter.objects.get_or_create(
        company_id=instance.pk, name=DEFAULT_CENTER_NAME, parent_id=None,
        defaults={"is_active": True},
    )
    if instance.default_cost_center_id != center.id:
        type(instance).objects.filter(pk=instance.pk).update(default_cost_center=center)
        instance.default_cost_center_id = center.id

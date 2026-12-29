"""الحقول المخصصة: تعريف لكل شركة، تحقق عند الحفظ، وقيم مربوطة بالمستند."""
from datetime import datetime

from django.core.exceptions import ValidationError

from apps.core.models import CustomField, CustomFieldValue


class CustomFieldError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def fields_for(company, entity, active_only=True):
    rows = CustomField.objects.filter(company=company, entity=entity)
    if active_only:
        rows = rows.filter(is_active=True)
    return rows.order_by("sort_order", "id")


def values_for(company, entity, entity_id):
    """{key: value} للمستند، مع تعريف كل حقل لعرضه في الشاشة."""
    fields = list(fields_for(company, entity))
    stored = {row.field_id: row.value
              for row in CustomFieldValue.objects.filter(field__in=fields, entity_id=entity_id)}
    return [{"field": field, "value": stored.get(field.id, "")} for field in fields]


def clean_value(field, raw):
    raw = (raw or "").strip()
    if not raw:
        if field.required:
            raise CustomFieldError(f"الحقل «{field.label_ar}» مطلوب.")
        return ""
    if field.field_type == "number":
        try:
            return str(float(raw.replace(",", "")))
        except ValueError:
            raise CustomFieldError(f"«{field.label_ar}» لازم يكون رقمًا.")
    if field.field_type == "date":
        try:
            datetime.strptime(raw, "%Y-%m-%d")
        except ValueError:
            raise CustomFieldError(f"«{field.label_ar}» لازم يكون تاريخًا بصيغة YYYY-MM-DD.")
        return raw
    if field.field_type == "choice":
        allowed = field.choice_list()
        if raw not in allowed:
            raise CustomFieldError(f"«{field.label_ar}» لازم يكون واحدًا من: {', '.join(allowed)}.")
        return raw
    return raw[:500]


def set_values(company, entity, entity_id, data):
    """يحفظ ما جاء في النموذج فقط، ويحذف القيمة لو المستخدم فرّغها."""
    saved, errors = [], []
    for field in fields_for(company, entity):
        if field.key not in data:
            continue
        try:
            value = clean_value(field, data.get(field.key))
        except CustomFieldError as error:
            errors.append(error.message)
            continue
        if value == "":
            CustomFieldValue.objects.filter(field=field, entity_id=entity_id).delete()
        else:
            CustomFieldValue.objects.update_or_create(field=field, entity_id=entity_id,
                                                      defaults={"value": value})
        saved.append(field.key)
    return {"saved": saved, "errors": errors}


def create_field(company, *, entity, key, label_ar, field_type="text", choices="", required=False):
    key = (key or "").strip().lower()
    label_ar = (label_ar or "").strip()
    if entity not in dict(CustomField.ENTITIES):
        raise CustomFieldError("نوع المستند غير معروف.")
    if not key or not key.replace("_", "").isalnum():
        raise CustomFieldError("المفتاح لازم يكون حروفًا إنجليزية وأرقامًا وشرطة سفلية فقط.")
    if not label_ar:
        raise CustomFieldError("اسم الحقل مطلوب.")
    if field_type not in dict(CustomField.TYPES):
        raise CustomFieldError("نوع الحقل غير معروف.")
    if field_type == "choice" and not [p for p in choices.split(",") if p.strip()]:
        raise CustomFieldError("حقل الاختيار يحتاج خيارًا واحدًا على الأقل.")
    if CustomField.objects.filter(company=company, entity=entity, key=key).exists():
        raise CustomFieldError("فيه حقل بنفس المفتاح لنفس النوع.")
    return CustomField.objects.create(company=company, entity=entity, key=key, label_ar=label_ar,
                                      field_type=field_type, choices=choices, required=required)

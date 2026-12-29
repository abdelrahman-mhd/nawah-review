"""هوية الطباعة وقوالبها: شعار واحد يظهر في كل المستندات (مهمة ٢٣ موجة ٢).

الشعار في ``CompanyBrand`` لا في القالب، فالقالب يقرأه وقت الطباعة؛ تغييره يسري
على الفاتورة وعرض السعر وكشف الحساب معًا بلا إعادة حفظ أي قالب.
"""
from apps.ledger.models import CompanyBrand, PrintTemplate

DOC_TYPES = ("invoice", "quote", "statement")


def brand_for(company):
    brand, _ = CompanyBrand.objects.get_or_create(company=company)
    return brand


def template_for(company, doc_type):
    """القالب الافتراضي للمستند، وإلا أول قالب من نوعه، وإلا لا شيء."""
    queryset = PrintTemplate.objects.filter(company=company, doc_type=doc_type)
    return queryset.filter(is_default=True).first() or queryset.order_by("id").first()


def print_context(company, doc_type):
    """ما تحتاجه ترويسة أي مستند مطبوع."""
    if doc_type not in DOC_TYPES:
        doc_type = "invoice"
    return {"brand": brand_for(company), "print_template": template_for(company, doc_type)}


def set_default(company, template):
    """قالب افتراضي واحد لكل نوع مستند."""
    PrintTemplate.objects.filter(company=company, doc_type=template.doc_type).exclude(
        pk=template.pk).update(is_default=False)
    if not template.is_default:
        template.is_default = True
        template.save(update_fields=["is_default"])
    return template

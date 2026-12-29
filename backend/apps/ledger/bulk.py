"""حذف/عكس مجموعة: أداة إدارية بحدود صريحة.

القاعدة: المسودة تُحذف، والمعتمد يُعكس فقط — لا حذف لمستند مرحّل ولا تعديل لأثر
محاسبي قائم. كل عنصر يُعالَج منفردًا، والفشل يُسجَّل باسم المستند وسببه.
"""
from django.db import transaction

from apps.core.services import write_audit
from apps.ledger.models import Invoice, JournalEntry
from apps.ledger.returns import return_invoice
from apps.ledger.services import reverse_journal


class BulkError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


DOC_TYPES = {"invoice": "فواتير", "journal": "قيود يومية"}
ACTIONS = {"delete_drafts": "حذف المسودات", "reverse": "عكس المعتمد"}

STATUS_FIELD = {"invoice": "status", "journal": "status"}


def _queryset(company, doc_type, date_from=None, date_to=None):
    if doc_type not in DOC_TYPES:
        raise BulkError("نوع مستند غير معروف.")
    model = Invoice if doc_type == "invoice" else JournalEntry
    rows = model.objects.filter(company=company)
    if date_from:
        rows = rows.filter(posting_date__gte=date_from)
    if date_to:
        rows = rows.filter(posting_date__lte=date_to)
    return rows


def _ref(row, doc_type):
    if doc_type == "invoice":
        return row.doc_number or f"#{row.id}"
    return f"#{row.id}"


def preview(company, doc_type, action, date_from=None, date_to=None):
    if action not in ACTIONS:
        raise BulkError("إجراء غير معروف.")
    rows = _queryset(company, doc_type, date_from, date_to).order_by("posting_date", "id")
    if action == "delete_drafts":
        eligible = rows.filter(status="draft")
        blocked = rows.exclude(status="draft").count()
    else:
        eligible = rows.filter(status="posted")
        blocked = rows.exclude(status="posted").count()
    documents = [{"id": row.id, "ref": _ref(row, doc_type), "date": row.posting_date,
                  "status": row.get_status_display(),
                  "amount": getattr(row, "grand_total", None)} for row in eligible[:200]]
    return {"documents": documents, "count": eligible.count(), "blocked": blocked}


@transaction.atomic
def apply(company, doc_type, action, ids, *, actor=None, reason=""):
    if action not in ACTIONS:
        raise BulkError("إجراء غير معروف.")
    if not ids:
        raise BulkError("اختر مستندًا واحدًا على الأقل.")
    reason = (reason or "").strip()
    if action == "reverse" and not reason:
        raise BulkError("العكس يحتاج سببًا مكتوبًا يُسجَّل في التدقيق.")

    rows = list(_queryset(company, doc_type).filter(id__in=ids))
    if not rows:
        raise BulkError("لا مستندات مطابقة داخل هذه الشركة.")
    done, failed = [], []
    for row in rows:
        reference = _ref(row, doc_type)
        try:
            if action == "delete_drafts":
                if row.status != "draft":
                    raise BulkError("مستند معتمد لا يُحذف — استخدم العكس.")
                row.delete()
                done.append(reference)
            else:
                if row.status != "posted":
                    raise BulkError("العكس للمعتمد فقط.")
                if doc_type == "invoice":
                    return_invoice(row, reason=reason, actor=actor)
                else:
                    reverse_journal(row, actor=actor, reason=reason)
                done.append(reference)
        except Exception as error:  # سبب الفشل يُعرض للمستخدم كما هو
            failed.append({"ref": reference, "error": getattr(error, "message", None) or str(error)})

    write_audit(company_id=company.id, actor_id=getattr(actor, "id", None),
                action=f"bulk.{action}", entity_type=doc_type,
                entity_id=",".join(str(i) for i in ids)[:200],
                after={"done": done, "failed": failed, "reason": reason})
    return {"done": done, "failed": failed}

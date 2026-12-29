"""تعديل وحذف كشف بنكي.

الكشف بيتعدّل (اسم، فترة، أرصدة) لأنه غالبًا بيتستورد من ملف البنك وبيكون فيه
غلطة في الفترة. الحذف مسموح بس للكشف اللي مفيهوش أي سطر مطابق — لأن المطابقة
بتربط حركة بنك بقيد موجود، والتسوية ممكن تكون رحّلت قيد عمولة.
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction

from apps.core.dates import parse_eg_date
from apps.core.permissions import require_permission
from apps.ledger.models import BankStatement


class BankError(Exception):
    def __init__(self, message):
        self.message = message
        super().__init__(message)


def _amount(raw, label):
    try:
        return Decimal((raw or "0").replace(",", ""))
    except (InvalidOperation, ValueError):
        raise BankError(f"{label} غير صحيح.")


@transaction.atomic
def edit_statement(statement, data, actor=None):
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, statement.company, "bank.reconcile")
    start = parse_eg_date(data.get("period_start_text") or "")
    end = parse_eg_date(data.get("period_end_text") or "")
    if start is None or end is None:
        raise BankError("تاريخ الفترة غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
    if end < start:
        raise BankError("نهاية الفترة قبل بدايتها.")
    statement.name = (data.get("name") or statement.name or "")[:80]
    statement.period_start = start
    statement.period_end = end
    statement.opening_balance = _amount(data.get("opening_balance"), "الرصيد الافتتاحي")
    statement.closing_balance = _amount(data.get("closing_balance"), "الرصيد الختامي")
    statement.save(update_fields=["name", "period_start", "period_end",
                                  "opening_balance", "closing_balance"])
    return statement


@transaction.atomic
def delete_statement(statement, actor=None):
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, statement.company, "bank.reconcile")
    matched = statement.lines.filter(matched_entry__isnull=False).count()
    if matched:
        raise BankError(
            f"فيه {matched} سطر مطابق في الكشف — ألغي المطابقة الأول، وبعدها اقدر أحذفه."
        )
    statement.lines.all().delete()
    statement.delete()
    return True

"""جدول السداد (أقساط): توليد جدول على فاتورة ومتابعة المتأخر منها (مهمة ٢١ موجة ٢).

القسط يحمل تاريخه ومبلغه فقط؛ «المدفوع» يُستنتج من تسويات الفاتورة
(``invoice_remaining``) موزّعة على الأقساط بالترتيب — فلا حالة دفع مخزَّنة تتعارض
مع السندات. و«المتأخر» قسط تاريخه فات ومعليه باقٍ.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction

from apps.ledger.allocation import invoice_remaining
from apps.ledger.models import Installment, PaymentTerm
from apps.ledger.services import PostingError

ZERO = Decimal("0")
MONEY = Decimal("0.0001")


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY)


def split_amounts(total, count):
    """تقسيم مبلغ على أقساط متساوية، والباقي من التقريب على القسط الأخير."""
    total = _q(total)
    count = int(count)
    if count < 1:
        raise PostingError("INVALID_TERM", "عدد الأقساط يجب أن يكون ١ على الأقل.")
    base = _q(total / count)
    amounts = [base] * (count - 1)
    amounts.append(_q(total - base * (count - 1)))
    return amounts


def default_term(company):
    return PaymentTerm.objects.filter(company=company, is_default=True).first()


def create_schedule(invoice, *, count=None, first_due_days=None, interval_days=None,
                    start_date=None, term=None, replace=False):
    """توليد جدول سداد لفاتورة (٣ أقساط افتراضيًا).

    الفاتورة المرحّلة فقط تُجدَّل، ومجموع الأقساط = إجمالي الفاتورة بعد المرتجعات
    بالقرش. إعادة الجدولة ترفض إن كان على الفاتورة أي سداد، فلا يضيع تاريخ دفع.
    """
    if invoice.status == "cancelled":
        raise PostingError("INVOICE_CANCELLED", "لا يمكن جدولة فاتورة ملغاة.")
    if term is None:
        term = default_term(invoice.company)
    if count is None:
        count = term.installments_count if term is not None else 3
    if first_due_days is None:
        first_due_days = term.first_due_days if term is not None else 0
    if interval_days is None:
        interval_days = term.interval_days if term is not None else 30
    count = int(count)
    if count < 1 or count > 60:
        raise PostingError("INVALID_TERM", "عدد الأقساط بين ١ و٦٠.")

    existing = list(invoice.installments.order_by("sequence"))
    if existing and not replace:
        raise PostingError("SCHEDULE_EXISTS", "لهذه الفاتورة جدول سداد بالفعل.")
    settled = _q(Decimal(invoice.grand_total or 0) - Decimal(invoice.returned_total or 0)
                 - invoice_remaining(invoice))
    if existing and settled > 0:
        raise PostingError("SCHEDULE_HAS_PAYMENTS",
                           "لا تُعاد جدولة فاتورة عليها سداد — الأقساط تسجّل تاريخ الدفع.")

    total = _q(Decimal(invoice.grand_total or 0) - Decimal(invoice.returned_total or 0))
    if total <= 0:
        raise PostingError("INVALID_AMOUNT", "لا جدول سداد لفاتورة بلا مبلغ.")

    base_date = start_date or invoice.posting_date
    with transaction.atomic():
        invoice.installments.all().delete()
        amounts = split_amounts(total, count)
        rows = []
        for index, amount in enumerate(amounts, start=1):
            due = base_date + timedelta(days=int(first_due_days) + (index - 1) * int(interval_days))
            rows.append(Installment.objects.create(
                company=invoice.company, invoice=invoice, sequence=index,
                due_date=due, amount=amount,
            ))
    return rows


def schedule_rows(invoice, today=None):
    """أقساط الفاتورة مع المدفوع والباقي والحالة — مشتقة من تسويات الفاتورة."""
    from django.utils import timezone

    today = today or timezone.localdate()
    installments = list(invoice.installments.order_by("sequence"))
    if not installments:
        return []
    total = _q(Decimal(invoice.grand_total or 0) - Decimal(invoice.returned_total or 0))
    settled = _q(total - invoice_remaining(invoice))
    remaining_paid = max(settled, ZERO)
    rows = []
    for installment in installments:
        amount = _q(installment.amount)
        paid = min(amount, remaining_paid)
        remaining_paid = _q(remaining_paid - paid)
        outstanding = _q(amount - paid)
        if outstanding <= 0:
            status = "paid"
        elif installment.due_date < today:
            status = "overdue"
        else:
            status = "pending"
        rows.append({
            "installment": installment,
            "sequence": installment.sequence,
            "due_date": installment.due_date,
            "amount": amount,
            "paid": paid,
            "outstanding": outstanding,
            "status": status,
            "days_late": (today - installment.due_date).days if status == "overdue" else 0,
        })
    return rows


def schedule_summary(invoice, today=None):
    rows = schedule_rows(invoice, today=today)
    overdue = [row for row in rows if row["status"] == "overdue"]
    return {
        "rows": rows,
        "count": len(rows),
        "total": _q(sum((row["amount"] for row in rows), ZERO)),
        "paid": _q(sum((row["paid"] for row in rows), ZERO)),
        "outstanding": _q(sum((row["outstanding"] for row in rows), ZERO)),
        "overdue_count": len(overdue),
        "overdue_amount": _q(sum((row["outstanding"] for row in overdue), ZERO)),
        # أقرب قسط لم يحن بعد (القائم)؛ المتأخر له عدّاده الخاص
        "next_due": next((row for row in rows if row["status"] == "pending"), None),
        "first_unpaid": next((row for row in rows if row["status"] != "paid"), None),
        "has_overdue": bool(overdue),
    }


def overdue_report(company, today=None):
    """كل الأقساط المتأخرة في المنشأة، الأقدم استحقاقًا أولًا."""
    from django.utils import timezone

    today = today or timezone.localdate()
    invoices = (invoice_model().objects.filter(company=company, installments__due_date__lt=today,
                                              installments__isnull=False)
                .distinct().prefetch_related("installments"))
    rows, total = [], ZERO
    for invoice in invoices:
        for row in schedule_rows(invoice, today=today):
            if row["status"] != "overdue":
                continue
            rows.append({**row, "invoice": invoice})
            total = _q(total + row["outstanding"])
    rows.sort(key=lambda row: (row["due_date"], row["invoice"].id))
    return {
        "rows": rows,
        "count": len(rows),
        "total": total,
        "invoices": len({row["invoice"].id for row in rows}),
    }


def invoice_model():
    from apps.ledger.models import Invoice

    return Invoice

"""تكرار الفواتير: إصدار دوري تلقائي بلا تدخل (مهمة ٢٢ موجة ٢).

الإصدار ليس مسارًا محاسبيًا جديدًا: كل دورة تُنشئ فاتورة عادية عبر
``create_invoice`` ثم ``post_invoice`` إن كان القالب يترحّل تلقائيًا. القالب
يتقدّم بعد الإصدار، ويُصدر ما فات من دورات (بحد أقصى لكل تشغيل) فلا تتراكم
فواتير بالآلاف إذا توقف التشغيل شهورًا.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Invoice, RecurringInvoice
from apps.ledger.services import PostingError

MAX_CATCH_UP = 12          # أقصى عدد دورات تُصدر في تشغيل واحد لكل قالب


def advance_date(current, frequency):
    """الموعد التالي بعد دورة واحدة."""
    if frequency == "weekly":
        return current + timedelta(days=7)
    if frequency == "quarterly":
        month = current.month + 3
        year = current.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        day = min(current.day, _days_in_month(year, month))
        return date(year, month, day)
    month = current.month + 1
    year = current.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(current.day, _days_in_month(year, month))
    return date(year, month, day)


def _days_in_month(year, month):
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - timedelta(days=1)).day


def issue_once(recurring, run_date=None, actor=None):
    """إصدار فاتورة واحدة من القالب بتاريخ الاستحقاق، وترحيلها إن كان مطلوبًا."""
    run_date = run_date or recurring.next_run_date
    lines = [{
        "description": line.description,
        "quantity": line.quantity,
        "unit_price": line.unit_price,
        "item": line.item,
        "warehouse": line.warehouse,
    } for line in recurring.lines.order_by("line_no")]
    if not lines:
        raise PostingError("EMPTY_INVOICE", "القالب بلا بنود — أضف بندًا قبل التشغيل.")
    invoice = create_invoice(
        recurring.company, customer_name=recurring.customer_name, posting_date=run_date,
        lines=lines, kind="sales", party=recurring.party, cost_center=recurring.cost_center,
        tax_template=recurring.tax_template, actor=actor,
    )
    if recurring.auto_post:
        post_invoice(invoice, actor=actor)
    return invoice


def run_due(company=None, today=None, actor=None, limit=MAX_CATCH_UP):
    """إصدار كل الفواتير المستحقة حتى اليوم. يعيد قائمة (القالب، الفاتورة).

    التشغيل متكرر آمن: بعد الإصدار يتقدّم ``next_run_date``، فالنداء الثاني في
    نفس اليوم لا يُصدر شيئًا.
    """
    today = today or date.today()
    queryset = RecurringInvoice.objects.filter(is_active=True, next_run_date__lte=today)
    if company is not None:
        queryset = queryset.filter(company=company)
    issued = []
    for recurring in queryset.select_related("company").order_by("next_run_date", "id"):
        with transaction.atomic():
            runs = 0
            while (recurring.next_run_date <= today and runs < limit
                   and (recurring.end_date is None or recurring.next_run_date <= recurring.end_date)):
                invoice = issue_once(recurring, run_date=recurring.next_run_date, actor=actor)
                recurring.last_run_date = recurring.next_run_date
                recurring.created_count += 1
                recurring.next_run_date = advance_date(recurring.next_run_date, recurring.frequency)
                if recurring.end_date is not None and recurring.next_run_date > recurring.end_date:
                    recurring.is_active = False
                recurring.save(update_fields=["last_run_date", "created_count", "next_run_date",
                                              "is_active"])
                issued.append((recurring, invoice))
                runs += 1
    return issued


def recurring_summary(company):
    """ملخص الشاشة: نشطة، متأخرة عن موعدها، وما أُصدر منها."""
    today = date.today()
    queryset = RecurringInvoice.objects.filter(company=company)
    active = queryset.filter(is_active=True)
    return {
        "total": queryset.count(),
        "active": active.count(),
        "due": active.filter(next_run_date__lte=today).count(),
        "invoices": sum(item.created_count for item in queryset),
        "next": active.order_by("next_run_date").first(),
    }


def created_invoices(recurring):
    """فواتير القالب: العميل نفسه وتاريخ الإصدار من مواعيده."""
    return (Invoice.objects.filter(company=recurring.company, kind="sales",
                                   customer_name=recurring.customer_name)
            .order_by("-posting_date", "-id")[:20])

"""السنوات المالية: إنشاء سنة جديدة بفتراتها، والسنة القادمة، والإقفال السنوي.

القاعدة: السنة المالية تبدأ في الشهر اللي في `company.fiscal_year_start_month`
(يناير افتراضيًا)، وفتراتها شهرية من بدايتها لنهايتها. الترحيل بيتطلب سنة
مالية وفترة تغطي التاريخ، فمن غير سنة جديدة الشركة بتتوقف.
"""
from datetime import date, timedelta

from django.db import transaction

from apps.core.models import AccountingPeriod, FiscalYear
from apps.core.permissions import require_permission
from apps.ledger.services import PostingError, close_period


class FiscalError(Exception):
    def __init__(self, message):
        self.message = message
        super().__init__(message)


def year_bounds(company, start_year):
    """(أول يوم، آخر يوم) لسنة مالية تبدأ في السنة الميلادية `start_year`."""
    month = company.fiscal_year_start_month or 1
    month = min(max(int(month), 1), 12)
    start = date(start_year, month, 1)
    next_start = date(start_year + 1, month, 1)
    return start, next_start - timedelta(days=1)


def year_name(start, end):
    return str(start.year) if (start.year == end.year) else f"{start.year}/{end.year}"


def month_periods(start, end):
    """فترات شهرية تقطع [start, end] بالضبط، آخر فترة تنتهي عند نهاية السنة."""
    out = []
    cursor = start
    while cursor <= end:
        next_month = date(cursor.year + (cursor.month == 12), (cursor.month % 12) + 1, 1)
        out.append((cursor, min(next_month - timedelta(days=1), end)))
        cursor = next_month
    return out


def existing_year(company, start, end):
    return FiscalYear.objects.filter(
        company=company, start_date__lte=end, end_date__gte=start
    ).first()


@transaction.atomic
def create_year(company, start_year, actor=None):
    """ينشئ سنة مالية وفتراتها. يرفض التداخل مع سنة موجودة."""
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, company, "period.close")
    start, end = year_bounds(company, start_year)
    clash = existing_year(company, start, end)
    if clash is not None:
        raise FiscalError(
            f"فيه سنة مالية متداخلة مع الفترة {start:%d/%m/%Y} — {end:%d/%m/%Y} "
            f"(«{clash.name}»)."
        )
    year = FiscalYear.objects.create(
        company=company, name=year_name(start, end), start_date=start, end_date=end
    )
    for period_start, period_end in month_periods(start, end):
        AccountingPeriod.objects.create(
            company=company, name=period_start.strftime("%Y-%m"), start_date=period_start,
            end_date=period_end,
        )
    return year


def next_start_year(company):
    """السنة الميلادية اللي تبدأ فيها السنة المالية القادمة."""
    latest = FiscalYear.objects.filter(company=company).order_by("-end_date").first()
    today = date.today()
    if latest is None:
        return today.year
    return latest.end_date.year + 1


def create_next_year(company, actor=None):
    return create_year(company, next_start_year(company), actor=actor)


def latest_year(company):
    return FiscalYear.objects.filter(company=company).order_by("-end_date").first()


def close_preview(company, year):
    """أرقام الإقفال قبل تنفيذه: صافي الربح وعدد الحسابات اللي هتتقفل."""
    from django.db.models import Sum

    from apps.ledger.models import GLEntry

    rows = (
        GLEntry.objects.filter(
            company=company, posting_date__lte=year.end_date,
            account__root_type__in=["income", "expense"],
        )
        .values("account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    accounts = 0
    net = 0
    for row in rows:
        balance = (row["debit"] or 0) - (row["credit"] or 0)
        if balance:
            accounts += 1
            net += balance
    return {
        "year": year,
        "accounts": accounts,
        # مدين - دائن على الإيرادات والمصروفات: الموجب يعني خسارة، السالب ربح.
        "net": -net,
        "closing_account": company.retained_earnings_account,
        "already_closed": year_is_closed(company, year),
    }


def year_is_closed(company, year):
    from apps.ledger.models import Posting

    return Posting.objects.filter(
        company=company, voucher_type="Period Closing Voucher", voucher_id=str(year.end_date)
    ).exists()


@transaction.atomic
def close_year(company, year, actor=None, request_id=""):
    """يقفل السنة: قيد إقفال للأرباح المحتجزة، وبعدها كل فتراتها مقفولة نهائيًا."""
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, company, "period.close")
    if year.company_id != company.id:
        raise FiscalError("السنة المالية لا تنتمي إلى هذه الشركة.")
    if year_is_closed(company, year):
        raise FiscalError(f"السنة «{year.name}» مقفولة بالفعل.")
    try:
        posting = close_period(company, year.end_date, actor=actor, request_id=request_id)
    except PostingError as exc:
        raise FiscalError(exc.message) from exc
    AccountingPeriod.objects.filter(
        company=company, start_date__gte=year.start_date, end_date__lte=year.end_date
    ).update(status="hard_closed")
    return posting


def reopen_year(company, year, actor=None, request_id=""):
    """إعادة فتح سنة مقفولة: عكس قيد الإقفال وفتح فتراتها.

    الإقفال بيفتح سنة جديدة؛ فإعادة فتح سنة قديمة لازم تكون قرارًا واعيًا
    ومسجّلًا، وبتعيد الفترات لحالة «مفتوحة» بعد عكس قيد الإقفال.
    """
    from apps.ledger.models import Posting
    from apps.ledger.services import reverse_posting

    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, company, "period.reopen")
    posting = Posting.objects.filter(
        company=company, voucher_type="Period Closing Voucher", voucher_id=str(year.end_date)
    ).first()
    if posting is None:
        raise FiscalError("السنة مش مقفولة أصلًا.")
    reverse_posting(posting, actor=actor, request_id=request_id)
    AccountingPeriod.objects.filter(
        company=company, start_date__gte=year.start_date, end_date__lte=year.end_date,
        status="hard_closed",
    ).update(status="open")
    return True

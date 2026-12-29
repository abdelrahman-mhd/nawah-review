"""Posting gateway: the only path that writes GL entries.

Provenance: original code. Design reference: NAWAH V3.2 §4.2, §4.5, §4.7, §4.10.
Integrity is enforced twice: here (fast, friendly errors) and by deferred
PostgreSQL constraint triggers at COMMIT (migrations/0002_ledger_integrity.py).
"""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

import json

from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.models import Account
from apps.core.models import AccountingPeriod, Company, FiscalYear, NumberSequence
from apps.core.services import queue_event, write_audit
from apps.ledger.models import GLEntry, JournalEntry, Posting
from apps.core.permissions import PermissionDenied, require_permission
from vendor.erpnext_gpl.period_closing import closing_lines
from vendor.erpnext_gpl.account_rules import (
    AccountRuleError,
    check_balance_must_be,
    check_frozen_account,
    check_group_account,
    check_reversible,
)

MONEY = Decimal("0.0001")


class PostingError(Exception):
    """Raised with a machine code and an Arabic message."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass
class GLLine:
    account_id: int
    cost_center_id: int | None = None
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    currency_code: str = ""  # "" = عملة المنشأة؛ تُضبط فقط لسطر بعملة أجنبية
    txn_currency: str = ""
    txn_rate: Decimal = Decimal("0")
    party_type: str = ""
    party_id: str = ""
    against: str = ""
    against_voucher_type: str = ""
    against_voucher_id: str = ""
    voucher_detail_id: str = ""
    remarks: str = ""
    is_opening: bool = False
    meta: dict = field(default_factory=dict)


def _apply_currency(lines, company) -> None:
    """Convert foreign-currency lines to the company currency.

    Each line in a foreign currency must carry a rate. Amounts are given in the
    transaction currency and converted to base currency here, mirroring the
    debit/credit + debit_in_account_currency pair ERPNext keeps on GL Entry.
    """
    for index, line in enumerate(lines, start=1):
        currency = (line.txn_currency or line.currency_code or company.currency_code or "").upper()
        if currency == company.currency_code:
            line.txn_currency = ""
            line.txn_rate = Decimal("1")
            line.debit_fc = line.debit
            line.credit_fc = line.credit
            continue
        rate = _q(line.txn_rate)
        if rate <= 0:
            raise PostingError(
                "MISSING_EXCHANGE_RATE",
                f"السطر {index}: عملة {currency} تحتاج سعر صرف مقابل {company.currency_code}.",
            )
        line.txn_currency = currency
        line.txn_rate = rate
        line.debit_fc = _q(line.debit)
        line.credit_fc = _q(line.credit)
        line.debit = _q(_q(line.debit) * rate)
        line.credit = _q(_q(line.credit) * rate)

    # ERPNext allows an entry whose lines sit in different currencies (buying
    # foreign cash with base currency, for example); the base-currency balance
    # below is what must hold, so no per-currency balance is required here.


def _guard(actor, company, permission: str) -> None:
    """Service-layer permission check. Internal calls without an actor skip it."""
    if actor is None or not getattr(actor, "pk", None):
        return
    require_permission(actor, company, permission)


def _accounts_for(lines):
    """Fetch every account touched by a posting in one query."""
    from apps.accounts.models import Account

    ids = {line.account_id for line in lines if line.account_id}
    return Account.objects.filter(id__in=ids)


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def _fiscal_year(company: Company, posting_date):
    return (
        FiscalYear.objects.filter(company=company, start_date__lte=posting_date, end_date__gte=posting_date)
        .order_by("start_date")
        .first()
    )


def _check_period(company: Company, posting_date, allow_soft_closed: bool = False):
    period = AccountingPeriod.objects.filter(
        company=company, start_date__lte=posting_date, end_date__gte=posting_date
    ).first()
    if period is None:
        # الشركة اللي ليها فترات معرّفة لازم التاريخ يقع في واحدة منها؛ الشركة
        # اللي مالهاش فترات خالص (بيانات قديمة) بتترحّل زي ما كانت.
        if not AccountingPeriod.objects.filter(company=company).exists():
            return
        raise PostingError(
            "NO_PERIOD",
            f"لا توجد فترة محاسبية تغطي {posting_date:%d/%m/%Y} — أنشئ فترات السنة المالية "
            "من شاشة «الفترات المالية».",
        )
    if period.status == "hard_closed":
        raise PostingError("PERIOD_CLOSED", f"الفترة المحاسبية «{period.name}» مقفولة. اختر تاريخًا آخر.")
    if period.status == "soft_closed" and not allow_soft_closed:
        raise PostingError(
            "PERIOD_SOFT_CLOSED",
            f"الفترة «{period.name}» مقفولة قفلًا ناعمًا؛ راجع المستشار قبل الترحيل فيها.",
        )


def post_voucher(
    *,
    company: Company,
    voucher_type: str,
    voucher_id: str,
    posting_date,
    lines: list[GLLine],
    actor=None,
    revision: int = 1,
    request_id: str = "",
    allow_rounding: bool = True,
    permission: str | None = "journal.post",
    allow_soft_closed: bool = False,
) -> Posting:
    """Validate, balance and write a posting atomically."""
    if permission:
        _guard(actor, company, permission)
    if not lines:
        raise PostingError("EMPTY_POSTING", "لا يمكن ترحيل مستند بدون سطور قيود.")

    accounts = {account.id: account for account in _accounts_for(lines)}

    for index, line in enumerate(lines, start=1):
        debit, credit = _q(line.debit), _q(line.credit)
        if debit < 0 or credit < 0:
            raise PostingError("NEGATIVE_AMOUNT", f"السطر {index}: المبالغ لا تكون سالبة.")
        if debit > 0 and credit > 0:
            raise PostingError("BOTH_SIDES", f"السطر {index}: لا يمكن أن يكون مدينًا ودائنًا معًا.")
        if debit == 0 and credit == 0:
            raise PostingError("ZERO_LINE", f"السطر {index}: مبلغ صفر غير مسموح.")
        account = accounts.get(line.account_id)
        if account is not None:
            try:
                check_group_account(account)
                check_frozen_account(account)
                check_balance_must_be(account, debit - credit)
            except AccountRuleError as exc:
                raise PostingError(exc.code, exc.message) from exc

    _apply_currency(lines, company)

    total_debit = sum((_q(line.debit) for line in lines), Decimal("0"))
    total_credit = sum((_q(line.credit) for line in lines), Decimal("0"))
    diff = (total_debit - total_credit).quantize(MONEY)

    if diff != 0:
        if not allow_rounding or abs(diff) > Decimal("0.0100"):
            raise PostingError(
                "LEDGER_UNBALANCED",
                f"القيد غير متوازن: المدين {total_debit} والدائن {total_credit} (الفرق {diff}).",
            )
        round_off = company.round_off_account
        if round_off is None:
            raise PostingError("NO_ROUND_OFF_ACCOUNT", "لا يوجد حساب لفروق التقريب في إعدادات الشركة.")
        # A positive difference means credits are short: credit the round-off account.
        if diff > 0:
            lines.append(GLLine(account_id=round_off.id, credit=diff, remarks="فرق تقريب"))
            total_credit += diff
        else:
            lines.append(GLLine(account_id=round_off.id, debit=-diff, remarks="فرق تقريب"))
            total_debit += -diff

    with transaction.atomic():
        _check_period(company, posting_date, allow_soft_closed=allow_soft_closed)
        fiscal_year = _fiscal_year(company, posting_date)
        if fiscal_year is None:
            raise PostingError("NO_FISCAL_YEAR", "لا توجد سنة مالية تغطي تاريخ الترحيل.")

        # المركز الافتراضي للمنشأة يملأ أي سطر بلا مركز (الخطة §٢٫٨)، فلا يبقى
        # سطر جديد بلا بُعد. الدالة في قاعدة البيانات تفعل نفس الشيء كضمانة أخيرة.
        default_center = company.default_cost_center_id
        if default_center:
            for line in lines:
                if not line.cost_center_id:
                    line.cost_center_id = default_center

        payload = [
            {
                "account_id": line.account_id,
                "cost_center_id": line.cost_center_id,
                "debit": str(_q(line.debit)),
                "credit": str(_q(line.credit)),
                "debit_fc": str(_q(line.debit_fc if line.txn_currency else line.debit)),
                "credit_fc": str(_q(line.credit_fc if line.txn_currency else line.credit)),
                "txn_currency": line.txn_currency,
                "txn_rate": str(line.txn_rate if line.txn_currency else Decimal("1")),
                "party_type": line.party_type,
                "party_id": line.party_id,
                "against": line.against,
                "against_voucher_type": line.against_voucher_type,
                "against_voucher_id": line.against_voucher_id,
                "voucher_detail_id": line.voucher_detail_id,
                "is_opening": line.is_opening,
                "is_advance": getattr(line, "is_advance", False),
                "fiscal_year": fiscal_year.name,
                "remarks": line.remarks,
            }
            for line in lines
        ]
        # Every posting is written by the SECURITY DEFINER function, so the app
        # role needs no INSERT on the ledger tables (migrations/0008).
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT nawah_append_posting(%s, %s, %s, %s, %s, %s, %s::jsonb, %s)",
                [
                    company.id, voucher_type, str(voucher_id), revision, posting_date,
                    company.currency_code, json.dumps(payload, default=str),
                    getattr(actor, "id", None),
                ],
            )
            posting_id = cursor.fetchone()[0]
        posting = Posting.objects.get(pk=posting_id)
        entries = list(posting.entries.all())

        write_audit(
            company_id=company.id,
            actor_id=getattr(actor, "id", None),
            action="posting.committed",
            entity_type=voucher_type,
            entity_id=str(voucher_id),
            after={
                "posting_id": posting.id,
                "total_debit": str(total_debit),
                "total_credit": str(total_credit),
                "lines": len(entries),
            },
            request_id=request_id,
        )
        queue_event(
            company_id=company.id,
            event_type="posting.committed",
            entity_type=voucher_type,
            entity_id=str(voucher_id),
            payload={"posting_id": posting.id},
        )
        return posting


def post_journal(journal: JournalEntry, actor=None, request_id: str = "") -> Posting:
    _guard(actor, journal.company, "journal.post")
    if journal.status != "draft":
        raise PostingError("ALREADY_POSTED", "هذا القيد معتمد بالفعل أو ملغى.")
    lines = list(journal.lines.select_related("account").order_by("line_no"))
    if not journal.doc_number:
        year = str(journal.posting_date.year)
        sequence, _ = NumberSequence.objects.get_or_create(
            company=journal.company, doc_type="journal", fiscal_year=year, defaults={"prefix": "JV-"}
        )
        journal.doc_number = sequence.take()
        journal.save(update_fields=["doc_number"])

    posting = post_voucher(
        company=journal.company,
        voucher_type="Journal Entry",
        voucher_id=str(journal.id),
        posting_date=journal.posting_date,
        lines=[
            GLLine(
                account_id=line.account_id,
                debit=line.debit,
                credit=line.credit,
                remarks=line.description,
                against_voucher_type="Journal Entry",
                against_voucher_id=str(journal.id),
            )
            for line in lines
        ],
        actor=actor,
        request_id=request_id,
    )
    journal.status = "posted"
    journal.posting = posting
    journal.save(update_fields=["status", "posting"])
    return posting


def reverse_posting(posting: Posting, actor=None, reason: str = "", request_id: str = "",
                    posting_date=None) -> Posting:
    """Post the mirror image of a posting. The original is never edited or deleted."""
    if posting.status == "reversed" or posting.reversed_by_id:
        raise PostingError("ALREADY_REVERSED", "هذا الترحيل ملغى بالعكس بالفعل.")
    try:
        check_reversible(posting.reversal_of_id is not None)
    except AccountRuleError as exc:
        raise PostingError(exc.code, exc.message) from exc
    entries = list(posting.entries.order_by("line_no"))
    if not entries:
        raise PostingError("EMPTY_POSTING", "لا يوجد ما يُعكس: الترحيل بلا سطور.")

    from django.db.models import Max

    highest = (
        Posting.objects.filter(
            company=posting.company, voucher_type=posting.voucher_type, voucher_id=posting.voucher_id
        ).aggregate(top=Max("voucher_revision"))["top"]
        or posting.voucher_revision
    )
    lines = [
        GLLine(
            account_id=entry.account_id,
            debit=entry.credit,
            credit=entry.debit,
            remarks=(f"عكس: {entry.remarks}" if entry.remarks else "عكس قيد")[:300],
            against_voucher_type=entry.against_voucher_type,
            against_voucher_id=entry.against_voucher_id,
        )
        for entry in entries
    ]
    with transaction.atomic():
        reversal = post_voucher(
            company=posting.company,
            voucher_type=posting.voucher_type,
            voucher_id=posting.voucher_id,
            posting_date=posting_date or posting.posting_date,
            lines=lines,
            actor=actor,
            revision=highest + 1,
            request_id=request_id,
            allow_rounding=False,
        )
        reversal.reversal_of = posting
        reversal.save(update_fields=["reversal_of"])
        posting.status = "reversed"
        posting.reversed_by = reversal
        posting.save(update_fields=["status", "reversed_by"])
        write_audit(
            company_id=posting.company_id,
            actor_id=getattr(actor, "id", None),
            action="posting.reversed",
            entity_type=posting.voucher_type,
            entity_id=str(posting.voucher_id),
            before={"posting_id": posting.id, "status": "committed"},
            after={"posting_id": posting.id, "status": "reversed", "reversal_id": reversal.id,
                   "reason": reason[:500]},
            request_id=request_id,
        )
        queue_event(
            company_id=posting.company_id,
            event_type="posting.reversed",
            entity_type=posting.voucher_type,
            entity_id=str(posting.voucher_id),
            payload={"posting_id": posting.id, "reversal_id": reversal.id},
        )
    return reversal


def reverse_journal(journal: JournalEntry, actor=None, reason: str = "", request_id: str = "") -> Posting:
    _guard(actor, journal.company, "journal.reverse")
    if journal.status != "posted" or journal.posting_id is None:
        raise PostingError("NOT_POSTED", "لا يمكن عكس قيد غير معتمد.")
    reversal = reverse_posting(journal.posting, actor=actor, reason=reason, request_id=request_id)
    journal.status = "reversed"
    journal.save(update_fields=["status"])
    return reversal


def account_ledger(company: Company, account_id: int, date_from=None, date_to=None):
    """Running-balance statement for one account, built from the append-only ledger."""
    rows = GLEntry.objects.filter(company=company, account_id=account_id)
    if date_from:
        rows = rows.filter(posting_date__gte=date_from)
    if date_to:
        rows = rows.filter(posting_date__lte=date_to)
    rows = rows.order_by("posting_date", "id")

    opening = Decimal("0")
    if date_from:
        prior = GLEntry.objects.filter(company=company, account_id=account_id, posting_date__lt=date_from)
        opening = sum((entry.debit - entry.credit for entry in prior), Decimal("0"))

    balance = opening
    lines = []
    for entry in rows:
        balance += entry.debit - entry.credit
        lines.append({"entry": entry, "balance": _q(balance)})
    return {
        "opening": _q(opening),
        "closing": _q(balance),
        "lines": lines,
        "debit": _q(sum((e.debit for e in rows), Decimal("0"))),
        "credit": _q(sum((e.credit for e in rows), Decimal("0"))),
    }


def cost_center_ids(cost_center):
    """المركز المطلوب وكل أبنائه: فلتر تقرير على مركز أب يشمل شجرته (الخطة §٢٫٨)."""
    if cost_center is None:
        return []
    from apps.ledger.models import CostCenter

    root_id = cost_center if isinstance(cost_center, int) else cost_center.id
    ids = [root_id]
    frontier = [root_id]
    while frontier:
        children = [
            child_id
            for child_id in CostCenter.objects.filter(parent_id__in=frontier).values_list("id", flat=True)
            if child_id not in ids
        ]
        ids.extend(children)
        frontier = children
    return ids


def trial_balance(company: Company, date_from=None, date_to=None, cost_center=None):
    """Trial balance with opening, period movement and closing per account.

    Structure follows ERPNext's Trial Balance report (opening / debit / credit /
    closing); the aggregation itself is written against NAWAH's GL table.
    """
    from django.db.models import Sum

    def _sums(queryset):
        return {
            row["account_id"]: (_q(row["debit"]), _q(row["credit"]))
            for row in queryset.values("account_id").annotate(debit=Sum("debit"), credit=Sum("credit"))
        }

    entries = GLEntry.objects.filter(company=company)
    if cost_center is not None:
        entries = entries.filter(cost_center_id__in=cost_center_ids(cost_center))
    if date_to:
        period = entries.filter(posting_date__lte=date_to)
    else:
        period = entries
    if date_from:
        period = period.filter(posting_date__gte=date_from)
        opening = _sums(entries.filter(posting_date__lt=date_from))
    else:
        opening = {}

    movement = _sums(period)
    accounts = {
        account.id: account
        for account in Account.objects.filter(
            id__in=set(movement) | set(opening)
        ).order_by("code")
    }

    result, total_debit, total_credit = [], Decimal("0"), Decimal("0")
    opening_total = Decimal("0")
    for account_id, account in accounts.items():
        opening_debit, opening_credit = opening.get(account_id, (Decimal("0"), Decimal("0")))
        debit, credit = movement.get(account_id, (Decimal("0"), Decimal("0")))
        opening_balance = opening_debit - opening_credit
        balance = debit - credit
        total_debit += debit
        total_credit += credit
        opening_total += opening_balance
        result.append({
            "account__code": account.code,
            "account__name_ar": account.name_ar,
            "account__root_type": account.root_type,
            "opening": _q(opening_balance),
            "debit": debit,
            "credit": credit,
            "balance": _q(balance),
            "closing": _q(opening_balance + balance),
        })
    return {
        "rows": result,
        "opening_total": _q(opening_total),
        "total_debit": total_debit,
        "total_credit": total_credit,
        "closing_total": _q(opening_total + total_debit - total_credit),
        "balanced": total_debit == total_credit,
        "date_from": date_from,
        "date_to": date_to,
        "generated_at": timezone.now(),
    }


def close_period(company: Company, period_end_date, closing_account=None, actor=None, request_id: str = "") -> Posting:
    """Post the closing entry that zeroes every P&L account into retained earnings."""
    _guard(actor, company, "period.close")
    closing_account = closing_account or company.retained_earnings_account
    if closing_account is None:
        raise PostingError(
            "NO_CLOSING_ACCOUNT",
            "لا يوجد حساب أرباح محتجزة في إعدادات الشركة؛ حدده قبل إقفال الفترة.",
        )
    if Posting.objects.filter(
        company=company, voucher_type="Period Closing Voucher", voucher_id=str(period_end_date)
    ).exists():
        raise PostingError("PERIOD_ALREADY_CLOSED", "هذه الفترة أُقفلت بالفعل.")

    from django.db.models import Sum

    balances = []
    rows = (
        GLEntry.objects.filter(
            company=company, posting_date__lte=period_end_date,
            account__root_type__in=["income", "expense"],
        )
        .values("account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("account_id")
    )
    for row in rows:
        balances.append((row["account_id"], _q(row["debit"]) - _q(row["credit"])))

    lines = closing_lines(balances, closing_account.id)
    if not lines:
        raise PostingError("NOTHING_TO_CLOSE", "لا توجد أرصدة إيرادات أو مصروفات لإقفالها.")

    with transaction.atomic():
        posting = post_voucher(
            company=company,
            voucher_type="Period Closing Voucher",
            voucher_id=str(period_end_date),
            posting_date=period_end_date,
            lines=[GLLine(account_id=line["account_id"], debit=line["debit"], credit=line["credit"],
                          remarks="قيد إقفال الفترة") for line in lines],
            actor=actor,
            request_id=request_id,
            allow_rounding=False,
        )
        write_audit(
            company_id=company.id,
            actor_id=getattr(actor, "id", None),
            action="period.closed",
            entity_type="Period Closing Voucher",
            entity_id=str(period_end_date),
            after={"posting_id": posting.id, "closing_account": closing_account.code,
                   "lines": len(lines)},
            request_id=request_id,
        )
        queue_event(
            company_id=company.id,
            event_type="period.closed",
            entity_type="Period Closing Voucher",
            entity_id=str(period_end_date),
            payload={"posting_id": posting.id},
        )
    return posting


def soft_close_period(company: Company, period: AccountingPeriod, actor=None, request_id: str = "") -> AccountingPeriod:
    """Lock a period for normal posting while still allowing a supervised entry.

    A soft close changes no balances: it is a bookkeeping guard, not a closing
    entry. Anything posted afterwards needs ``allow_soft_closed=True`` and is
    audited like any other posting.
    """
    _guard(actor, company, "period.close")
    if period.company_id != company.id:
        raise PostingError("COMPANY_MISMATCH", "الفترة لا تنتمي إلى هذه الشركة.")
    if period.status == "hard_closed":
        raise PostingError("PERIOD_CLOSED", "الفترة مقفولة قفلًا نهائيًا.")
    period.status = "soft_closed"
    period.save(update_fields=["status"])
    write_audit(
        company_id=company.id,
        actor_id=getattr(actor, "id", None),
        action="period.soft_closed",
        entity_type="Accounting Period",
        entity_id=str(period.id),
        after={"name": period.name, "start": str(period.start_date), "end": str(period.end_date)},
        request_id=request_id,
    )
    return period


def reopen_period(company: Company, period: AccountingPeriod, actor=None, request_id: str = "") -> AccountingPeriod:
    """Reopen a soft-closed period (hard closes are never reopened here)."""
    _guard(actor, company, "period.reopen")
    if period.company_id != company.id:
        raise PostingError("COMPANY_MISMATCH", "الفترة لا تنتمي إلى هذه الشركة.")
    if period.status == "hard_closed":
        raise PostingError("PERIOD_CLOSED", "الفترة مقفولة قفلًا نهائيًا ولا يُعاد فتحها من هنا.")
    period.status = "open"
    period.save(update_fields=["status"])
    write_audit(
        company_id=company.id,
        actor_id=getattr(actor, "id", None),
        action="period.reopened",
        entity_type="Accounting Period",
        entity_id=str(period.id),
        after={"name": period.name, "status": "open"},
        request_id=request_id,
    )
    return period

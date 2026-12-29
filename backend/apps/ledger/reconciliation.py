"""Bank reconciliation (V3.2 §8): match statement lines to ledger entries.

Provenance: original code. Matching is one-to-one by amount, inside a date
window, closest date first. Anything left unmatched is reported as a book item
(recorded, not on the statement) or a bank item (on the statement, not in the
books), and the difference between the two balances must equal the net of both.
"""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Account
from apps.ledger.models import BankStatement, BankStatementLine, GLEntry

MONEY = Decimal("0.0001")


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def create_statement(company, bank_account, period_start, period_end, opening_balance,
                     closing_balance, name="", lines=()):
    """Create a statement and its lines. ``lines`` items: date, description, amount, reference."""
    if bank_account.company_id != company.id:
        raise ValueError("الحساب البنكي لا ينتمي إلى هذه الشركة.")
    if period_end < period_start:
        raise ValueError("تاريخ نهاية الكشف قبل بدايته.")
    with transaction.atomic():
        statement = BankStatement.objects.create(
            company=company, bank_account=bank_account, name=name or f"كشف {period_end}",
            period_start=period_start, period_end=period_end,
            opening_balance=_q(opening_balance), closing_balance=_q(closing_balance),
        )
        for line in lines:
            BankStatementLine.objects.create(
                statement=statement,
                transaction_date=line["date"],
                description=line.get("description", ""),
                reference=line.get("reference", ""),
                amount=_q(line["amount"]),
            )
        return statement


def _unmatched_entries(statement, window_days):
    """Bank-account GL entries inside the window that no statement line has claimed."""
    start = statement.period_start - timedelta(days=window_days)
    end = statement.period_end + timedelta(days=window_days)
    taken = set(
        BankStatementLine.objects.filter(statement__company_id=statement.company_id,
                                         matched_entry__isnull=False)
        .values_list("matched_entry_id", flat=True)
    )
    return [
        entry for entry in GLEntry.objects.filter(
            company_id=statement.company_id, account_id=statement.bank_account_id,
            posting_date__gte=start, posting_date__lte=end,
        ).order_by("posting_date", "id")
        if entry.id not in taken
    ]


def auto_match(statement, window_days=7):
    """Match as many statement lines as possible; returns the count matched."""
    matched = 0
    with transaction.atomic():
        entries = _unmatched_entries(statement, window_days)
        used = set()
        for line in statement.lines.filter(matched_entry__isnull=True, is_excluded=False).order_by("transaction_date", "id"):
            best, best_gap = None, None
            for entry in entries:
                if entry.id in used:
                    continue
                book_amount = _q(entry.debit) - _q(entry.credit)  # debit = money in
                if book_amount != _q(line.amount):
                    continue
                gap = abs((entry.posting_date - line.transaction_date).days)
                if gap > window_days:
                    continue
                if best_gap is None or gap < best_gap:
                    best, best_gap = entry, gap
            if best is not None:
                line.matched_entry = best
                line.matched_at = timezone.now()
                line.save(update_fields=["matched_entry", "matched_at"])
                used.add(best.id)
                matched += 1
    return matched


def reconciliation(statement):
    """Book balance, statement balance and the items that explain the difference."""
    entries = GLEntry.objects.filter(
        company_id=statement.company_id, account_id=statement.bank_account_id,
        posting_date__lte=statement.period_end,
    )
    book_balance = sum((_q(e.debit) - _q(e.credit) for e in entries), Decimal("0"))

    lines = list(statement.lines.all())
    counted = [line for line in lines if not line.is_excluded]
    matched_lines = [line for line in counted if line.matched_entry_id]
    unmatched_lines = [line for line in counted if not line.matched_entry_id]
    matched_total = sum((_q(line.amount) for line in matched_lines), Decimal("0"))
    statement_total = sum((_q(line.amount) for line in lines), Decimal("0"))

    claimed = {line.matched_entry_id for line in matched_lines}
    book_items = [
        {
            "date": entry.posting_date,
            "voucher": f"{entry.posting.voucher_type} #{entry.posting_id}",
            "amount": _q(entry.debit) - _q(entry.credit),
        }
        for entry in _unmatched_entries(statement, 0)
        if entry.posting_date <= statement.period_end and entry.id not in claimed
    ]
    book_total = sum((item["amount"] for item in book_items), Decimal("0"))

    statement_balance = _q(statement.opening_balance) + statement_total
    difference = _q(book_balance - statement_balance)
    explained = _q(book_total - sum((_q(line.amount) for line in unmatched_lines), Decimal("0")))

    return {
        "statement": statement,
        "book_balance": _q(book_balance),
        "statement_balance": statement_balance,
        "closing_balance": _q(statement.closing_balance),
        "closing_matches": statement_balance == _q(statement.closing_balance),
        "difference": difference,
        "matched_count": len(matched_lines),
        "line_count": len(counted),
        "excluded_count": len(lines) - len(counted),
        "matched_total": _q(matched_total),
        "book_items": book_items,
        "book_total": _q(book_total),
        "bank_items": unmatched_lines,
        "excluded_items": [line for line in lines if line.is_excluded],
        "bank_total": _q(sum((_q(line.amount) for line in unmatched_lines), Decimal("0"))),
        "explained": explained,
        "balanced": difference == explained,
    }


RECONCILE_KINDS = {
    "fee": "عمولة بنك",
    "rounding": "فرق تقريب",
    "unknown": "حركة غير معروفة",
}


def reconcile_line(statement_line, kind, *, actor=None, request_id="", note=""):
    """Settle a statement line that has no matching document.

    ``fee`` and ``rounding`` post a small voucher (expense / rounding account
    against the bank) and link the line to its bank GL row. ``unknown`` posts
    nothing: the line is only flagged for review, as the plan requires.
    """
    from apps.accounts.models import Account
    from apps.ledger.services import GLLine, PostingError, post_voucher

    if kind not in RECONCILE_KINDS:
        raise PostingError("INVALID_KIND", "نوع التسوية غير معروف.")
    if statement_line.matched_entry_id:
        raise PostingError("ALREADY_MATCHED", "السطر مطابق بالفعل — ألغِ المطابقة أولًا.")
    if statement_line.is_excluded:
        raise PostingError("LINE_EXCLUDED", "السطر مستبعد — أرجعه قبل التسوية.")

    amount = _q(statement_line.amount)
    if kind == "unknown":
        statement_line.is_excluded = True
        statement_line.exclude_reason = (note or "حركة غير معروفة — للمراجعة")[:120]
        statement_line.save(update_fields=["is_excluded", "exclude_reason"])
        return None

    if amount == 0:
        raise PostingError("ZERO_AMOUNT", "سطر بمبلغ صفر لا يُسوّى.")
    company = statement_line.statement.company
    bank = statement_line.statement.bank_account
    if kind == "fee":
        target = Account.objects.filter(
            company=company, root_type="expense", is_group=False, deleted_at__isnull=True
        ).order_by("code").first()
        label = "عمولة بنك"
    else:
        target = Account.objects.filter(
            company=company, is_group=False, deleted_at__isnull=True, name_ar__icontains="تقريب"
        ).first() or Account.objects.filter(
            company=company, root_type="expense", is_group=False, deleted_at__isnull=True
        ).order_by("code").first()
        label = "فرق تقريب"
    if target is None:
        raise PostingError("NO_ACCOUNT", "لا يوجد حساب مصروفات لتسوية الحركة.")

    magnitude = abs(amount)
    if amount < 0:  # money left the bank: expense debit / bank credit
        lines = [
            GLLine(account_id=target.id, debit=magnitude, remarks=label),
            GLLine(account_id=bank.id, credit=magnitude, remarks=label),
        ]
    else:  # money came in: bank debit / expense credit
        lines = [
            GLLine(account_id=bank.id, debit=magnitude, remarks=label),
            GLLine(account_id=target.id, credit=magnitude, remarks=label),
        ]
    voucher_id = f"RECON-{statement_line.id}"
    posting = post_voucher(
        company=company, voucher_type="Bank Reconciliation", voucher_id=voucher_id,
        posting_date=statement_line.transaction_date, lines=lines, actor=actor,
        request_id=request_id, allow_rounding=False,
    )
    bank_entry = posting.entries.filter(account_id=bank.id).first()
    if bank_entry is not None:
        from django.utils import timezone

        statement_line.matched_entry = bank_entry
        statement_line.matched_at = timezone.now()
        statement_line.save(update_fields=["matched_entry", "matched_at"])
    return posting

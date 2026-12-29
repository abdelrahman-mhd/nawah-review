"""Foreign-currency revaluation (V3.2 §4.10).

Provenance: original code. Open foreign balances are restated at a new rate;
the difference is posted to the exchange difference account through the same
append-only gateway, so nothing is edited in place.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Sum

from apps.accounts.models import Account
from apps.core.models import NumberSequence
from apps.ledger.models import GLEntry
from apps.ledger.services import GLLine, PostingError, post_voucher

CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def open_foreign_balances(company, currency_code):
    """Base and foreign balance per account for one foreign currency."""
    rows = (
        GLEntry.objects.filter(company=company, txn_currency=currency_code.upper())
        .values("account_id", "account__code", "account__name_ar")
        .annotate(debit=Sum("debit"), credit=Sum("credit"), debit_fc=Sum("debit_fc"), credit_fc=Sum("credit_fc"))
        .order_by("account__code")
    )
    result = []
    for row in rows:
        base = _money(row["debit"] - row["credit"])
        foreign = _money(row["debit_fc"] - row["credit_fc"])
        if foreign == 0 and base == 0:
            continue
        result.append({
            "account_id": row["account_id"],
            "code": row["account__code"],
            "name": row["account__name_ar"],
            "base": base,
            "foreign": foreign,
        })
    return result


def revalue_currency(company, currency_code, new_rate, as_of, *, gain_loss_account=None,
                     actor=None, request_id=""):
    """Post the unrealized exchange difference at `new_rate`."""
    new_rate = Decimal(new_rate or 0)
    if new_rate <= 0:
        raise PostingError("INVALID_RATE", "سعر الصرف الجديد يجب أن يكون أكبر من صفر.")

    balances = open_foreign_balances(company, currency_code)
    if not balances:
        raise PostingError("NOTHING_TO_REVALUE", "لا توجد أرصدة بعملة أجنبية لإعادة تقييمها.")

    gain_loss = gain_loss_account or Account.objects.filter(
        company=company, code="5107", deleted_at__isnull=True
    ).first()
    if gain_loss is None:
        raise PostingError("NO_FX_ACCOUNT", "لا يوجد حساب فروق عملة (5107) في شجرة الحسابات.")

    lines = []
    total_difference = Decimal("0")
    for row in balances:
        restated = _money(row["foreign"] * new_rate)
        difference = _money(restated - row["base"])
        if difference == 0:
            continue
        total_difference += difference
        if difference > 0:
            lines.append(GLLine(account_id=row["account_id"], debit=difference,
                                remarks=f"إعادة تقييم {currency_code}"))
        else:
            lines.append(GLLine(account_id=row["account_id"], credit=-difference,
                                remarks=f"إعادة تقييم {currency_code}"))
    if not lines:
        raise PostingError("NOTHING_TO_REVALUE", "لا يوجد فرق بعد إعادة التقييم بهذا السعر.")

    if total_difference > 0:
        lines.append(GLLine(account_id=gain_loss.id, credit=total_difference, remarks="فروق عملة غير محققة"))
    else:
        lines.append(GLLine(account_id=gain_loss.id, debit=-total_difference, remarks="فروق عملة غير محققة"))

    with transaction.atomic():
        year = str(as_of.year)
        sequence, _ = NumberSequence.objects.get_or_create(
            company=company, doc_type="fx_revaluation", fiscal_year=year, defaults={"prefix": "FXR-"}
        )
        voucher_id = sequence.take()
        posting = post_voucher(
            company=company, voucher_type="Exchange Rate Revaluation", voucher_id=voucher_id,
            posting_date=as_of, lines=lines, actor=actor, request_id=request_id,
            allow_rounding=False,
        )
    return posting, total_difference

"""Landed cost: spread shipping and customs over the received lines (scenario 11)."""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from apps.accounts.models import Account
from apps.ledger.services import GLLine, PostingError, post_voucher
from apps.stock.services import StockError, receive

CENT = Decimal("0.0001")


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def allocate_charges(lines, charges):
    """Split `charges` across lines in proportion to their value.

    Returns the landed rate per line. The last line absorbs the rounding
    remainder so the allocated charges add up exactly.
    """
    total_value = sum((Decimal(line["qty"]) * Decimal(line["rate"]) for line in lines), Decimal("0"))
    total_charges = sum((Decimal(charge["amount"]) for charge in charges), Decimal("0"))
    if total_value <= 0:
        raise StockError("INVALID_VALUE", "قيمة البنود صفر؛ لا يمكن توزيع تكاليف الشحن.")
    result = []
    allocated = Decimal("0")
    for index, line in enumerate(lines):
        value = Decimal(line["qty"]) * Decimal(line["rate"])
        if index == len(lines) - 1:
            share = total_charges - allocated
        else:
            share = _q(total_charges * value / total_value)
            allocated += share
        landed_total = value + share
        result.append({
            "item": line["item"],
            "warehouse": line["warehouse"],
            "qty": Decimal(line["qty"]),
            "charge_share": share,
            "landed_rate": _q(landed_total / Decimal(line["qty"])),
        })
    return result


def post_landed_receipt(company, *, lines, charges, posting_date, supplier_name="", actor=None,
                        request_id=""):
    """Receive goods at their landed cost and post inventory against the supplier."""
    stock_account = Account.objects.filter(
        company=company, account_type="stock", is_group=False, deleted_at__isnull=True
    ).first()
    payable = Account.objects.filter(
        company=company, account_type="payable", is_group=False, deleted_at__isnull=True
    ).first()
    if not (stock_account and payable):
        raise PostingError("STOCK_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة: مخزون أو موردون.")

    allocation = allocate_charges(lines, charges)
    total_value = Decimal("0")
    with transaction.atomic():
        for row in allocation:
            receive(company, item=row["item"], warehouse=row["warehouse"], qty=row["qty"],
                    rate=row["landed_rate"], posting_date=posting_date,
                    voucher_type="Purchase Receipt", voucher_id=supplier_name[:60],
                    remarks="استلام بتكلفة شاملة")
            total_value += _q(row["qty"] * row["landed_rate"])
        posting = post_voucher(
            company=company, voucher_type="Purchase Receipt",
            voucher_id=f"PR-{posting_date}-{supplier_name[:40]}", posting_date=posting_date,
            lines=[
                GLLine(account_id=stock_account.id, debit=total_value, remarks="مخزون مستلم"),
                GLLine(account_id=payable.id, credit=total_value, remarks=supplier_name or "موردون"),
            ],
            actor=actor, request_id=request_id, allow_rounding=False, permission=None,
        )
    return posting, allocation

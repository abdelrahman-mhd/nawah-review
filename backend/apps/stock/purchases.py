"""Purchase returns at the entry cost (scenario 13).

Stock leaves at what it came in at, not at the price written on the return
document; any difference goes to the stock-difference account.
"""
from decimal import Decimal

from django.db import transaction

from apps.accounts.models import Account
from apps.ledger.services import GLLine, PostingError, post_voucher
from apps.stock.services import StockError, issue_at_rate


def return_purchase(company, *, item, warehouse, qty, entry_cost, return_price, posting_date,
                    supplier_name="", voucher_id="", actor=None, request_id=""):
    stock = Account.objects.filter(company=company, account_type="stock", is_group=False,
                                   deleted_at__isnull=True).first()
    payable = Account.objects.filter(company=company, account_type="payable", is_group=False,
                                     deleted_at__isnull=True).first()
    difference = Account.objects.filter(company=company, code="5106", deleted_at__isnull=True).first()
    if not (stock and payable):
        raise PostingError("STOCK_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة: مخزون أو موردون.")

    entry_cost = Decimal(entry_cost or 0)
    return_price = Decimal(return_price or entry_cost)
    with transaction.atomic():
        try:
            _, cost_value = issue_at_rate(
                company, item=item, warehouse=warehouse, qty=qty, rate=entry_cost,
                posting_date=posting_date, voucher_type="Purchase Return",
                voucher_id=voucher_id or supplier_name[:60], remarks="مرتجع شراء",
            )
        except StockError as exc:
            raise PostingError(exc.code, exc.message) from exc

        payable_value = (Decimal(qty) * return_price).quantize(Decimal("0.0001"))
        lines = [
            GLLine(account_id=payable.id, debit=payable_value, remarks=supplier_name or "موردون"),
            GLLine(account_id=stock.id, credit=cost_value, remarks="مرتجع شراء"),
        ]
        gap = payable_value - cost_value
        if gap and difference is not None:
            if gap > 0:
                lines.append(GLLine(account_id=difference.id, credit=gap, remarks="فرق سعر مرتجع"))
            else:
                lines.append(GLLine(account_id=difference.id, debit=-gap, remarks="فرق سعر مرتجع"))
        elif gap:
            raise PostingError("NO_STOCK_DIFFERENCE_ACCOUNT",
                               "فرق سعر المرتجع يحتاج حساب فروق تقييم المخزون (5106).")

        posting = post_voucher(
            company=company, voucher_type="Purchase Return",
            voucher_id=voucher_id or f"PRET-{posting_date}", posting_date=posting_date,
            lines=lines, actor=actor, request_id=request_id, allow_rounding=False, permission=None,
        )
    return posting, cost_value

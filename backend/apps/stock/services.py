"""Stock movements with moving weighted average and COGS (V3.2 §5.5)."""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Sum

from apps.stock.models import StockLedgerEntry

CENT = Decimal("0.0001")


class StockError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def _totals(item, warehouse):
    row = StockLedgerEntry.objects.filter(item=item, warehouse=warehouse).aggregate(
        qty=Sum("qty_change"), value=Sum("value_change")
    )
    return _q(row["qty"]), _q(row["value"])


def _check_backdated(item, warehouse, posting_date):
    """Scenario 22: a movement dated before the last one would rewrite history."""
    last = (
        StockLedgerEntry.objects.filter(item=item, warehouse=warehouse)
        .order_by("-posting_date", "-id")
        .values_list("posting_date", flat=True)
        .first()
    )
    if last and posting_date < last:
        raise StockError(
            "BACKDATED_ENTRY",
            f"لا يمكن تسجيل حركة بتاريخ {posting_date} قبل آخر حركة ({last}). استخدم تاريخًا لاحقًا.",
        )


def receive(company, *, item, warehouse, qty, rate, posting_date, voucher_type="", voucher_id="",
            remarks="", allow_backdated=False):
    """Goods in at a given cost; the moving average updates."""
    qty = _q(qty)
    rate = _q(rate)
    if qty <= 0:
        raise StockError("INVALID_QTY", "كمية الاستلام يجب أن تكون أكبر من صفر.")
    if not allow_backdated:
        _check_backdated(item, warehouse, posting_date)
    with transaction.atomic():
        current_qty, current_value = _totals(item, warehouse)
        value_change = _q(qty * rate)
        entry = StockLedgerEntry.objects.create(
            company=company, item=item, warehouse=warehouse, posting_date=posting_date,
            qty_change=qty, qty_after=_q(current_qty + qty), rate=rate, value_change=value_change,
            value_after=_q(current_value + value_change), voucher_type=voucher_type,
            voucher_id=voucher_id, remarks=remarks,
        )
        _sync_item(item)
        return entry


def issue(company, *, item, warehouse, qty, posting_date, voucher_type="", voucher_id="",
          remarks="", allow_negative=False, allow_backdated=False):
    """Goods out at the moving average; returns (entry, cogs)."""
    qty = _q(qty)
    if qty <= 0:
        raise StockError("INVALID_QTY", "كمية الصرف يجب أن تكون أكبر من صفر.")
    if not allow_backdated:
        _check_backdated(item, warehouse, posting_date)
    with transaction.atomic():
        current_qty, current_value = _totals(item, warehouse)
        if qty > current_qty and not allow_negative:
            raise StockError(
                "NEGATIVE_STOCK",
                f"الرصيد المتاح من «{item.name}» في «{warehouse.name}» هو {current_qty} فقط.",
            )
        rate = _q(current_value / current_qty) if current_qty else Decimal("0")
        value_change = _q(-qty * rate)
        entry = StockLedgerEntry.objects.create(
            company=company, item=item, warehouse=warehouse, posting_date=posting_date,
            qty_change=-qty, qty_after=_q(current_qty - qty), rate=rate, value_change=value_change,
            value_after=_q(current_value + value_change), voucher_type=voucher_type,
            voucher_id=voucher_id, remarks=remarks,
        )
        _sync_item(item)
        return entry, _q(qty * rate)


def _sync_item(item):
    """Keep the item's on-hand figures equal to the sum of its movements (I4)."""
    row = StockLedgerEntry.objects.filter(item=item).aggregate(
        qty=Sum("qty_change"), value=Sum("value_change")
    )
    item.qty_on_hand = _q(row["qty"])
    item.stock_value = _q(row["value"])
    item.valuation_rate = (
        _q(item.stock_value / item.qty_on_hand) if item.qty_on_hand else Decimal("0")
    )
    item.save(update_fields=["qty_on_hand", "stock_value", "valuation_rate"])


def adjust(company, *, item, warehouse, counted_qty, posting_date, remarks="جرد", voucher_id=""):
    """Stock count: move the book quantity to the counted one (scenario 25).

    A shortfall is valued at the current average; the value difference is
    reported so the caller can post it to the stock difference account.
    """
    counted_qty = _q(counted_qty)
    if counted_qty < 0:
        raise StockError("INVALID_QTY", "الكمية بعد الجرد لا تكون سالبة.")
    with transaction.atomic():
        current_qty, current_value = _totals(item, warehouse)
        difference = _q(counted_qty - current_qty)
        if difference == 0:
            raise StockError("NO_DIFFERENCE", "الكمية المجرودة مطابقة لرصيد الدفتر.")
        rate = _q(current_value / current_qty) if current_qty else Decimal("0")
        value_change = _q(difference * rate)
        entry = StockLedgerEntry.objects.create(
            company=company, item=item, warehouse=warehouse, posting_date=posting_date,
            qty_change=difference, qty_after=counted_qty, rate=rate, value_change=value_change,
            value_after=_q(current_value + value_change), voucher_type="Stock Reconciliation",
            voucher_id=voucher_id, remarks=remarks[:200],
        )
        _sync_item(item)
        return entry, _q(value_change)


def issue_at_rate(company, *, item, warehouse, qty, rate, posting_date, voucher_type="",
                  voucher_id="", remarks="", allow_negative=False):
    """Goods out at a stated cost (a purchase return leaves at the entry cost)."""
    qty = _q(qty)
    rate = _q(rate)
    if qty <= 0:
        raise StockError("INVALID_QTY", "كمية الصرف يجب أن تكون أكبر من صفر.")
    with transaction.atomic():
        current_qty, current_value = _totals(item, warehouse)
        if qty > current_qty and not allow_negative:
            raise StockError(
                "NEGATIVE_STOCK",
                f"الرصيد المتاح من «{item.name}» في «{warehouse.name}» هو {current_qty} فقط.",
            )
        value_change = _q(-qty * rate)
        entry = StockLedgerEntry.objects.create(
            company=company, item=item, warehouse=warehouse, posting_date=posting_date,
            qty_change=-qty, qty_after=_q(current_qty - qty), rate=rate, value_change=value_change,
            value_after=_q(current_value + value_change), voucher_type=voucher_type,
            voucher_id=voucher_id, remarks=remarks[:200],
        )
        _sync_item(item)
        return entry, _q(qty * rate)

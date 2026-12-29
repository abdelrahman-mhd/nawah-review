"""Cost of goods sold posting for sales invoices (scenario 21 end to end)."""
from decimal import Decimal

from django.db import transaction

from apps.accounts.models import Account
from apps.ledger.services import GLLine, PostingError, post_voucher
from apps.stock.services import StockError, issue


def post_cogs(invoice, actor=None, request_id=""):
    """Issue the sold quantities and post inventory -> COGS for the same amount."""
    stock_lines = [line for line in invoice.lines.all()
                   if line.item_id and line.item.is_stock_item and line.quantity]
    if not stock_lines:
        return None
    missing = [line for line in stock_lines if not line.warehouse_id]
    if missing:
        raise PostingError(
            "WAREHOUSE_REQUIRED",
            f"البند «{missing[0].item.name}» صنف مخزون بلا مخزن — حدد المخزن قبل الترحيل.",
        )

    stock_account = Account.objects.filter(
        company=invoice.company, account_type="stock", is_group=False, deleted_at__isnull=True
    ).first()
    cogs_account = Account.objects.filter(
        company=invoice.company, code="5101", deleted_at__isnull=True
    ).first()
    if not (stock_account and cogs_account):
        raise PostingError("STOCK_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة: مخزون أو تكلفة مبيعات.")

    total_cogs = Decimal("0")
    with transaction.atomic():
        for line in stock_lines:
            try:
                _, cogs = issue(
                    invoice.company, item=line.item, warehouse=line.warehouse, qty=line.quantity,
                    posting_date=invoice.posting_date, voucher_type="Sales Invoice",
                    voucher_id=invoice.doc_number, remarks=line.description[:150],
                )
            except StockError as exc:
                raise PostingError(exc.code, exc.message) from exc
            total_cogs += cogs
        if total_cogs == 0:
            return None
        posting = post_voucher(
            company=invoice.company, voucher_type="Stock Entry",
            voucher_id=f"COGS-{invoice.doc_number}",
            posting_date=invoice.posting_date,
            lines=[
                GLLine(account_id=cogs_account.id, debit=total_cogs,
                       cost_center_id=invoice.cost_center_id, remarks="تكلفة مبيعات"),
                GLLine(account_id=stock_account.id, credit=total_cogs,
                       cost_center_id=invoice.cost_center_id, remarks="صرف مخزون"),
            ],
            actor=actor, request_id=request_id, allow_rounding=False, permission=None,
        )
    return posting


def post_stock_difference(company, *, value_change, posting_date, voucher_id="", actor=None,
                          request_id=""):
    """Post a count difference to the stock-difference account (5106)."""
    from decimal import Decimal

    stock_account = Account.objects.filter(
        company=company, account_type="stock", is_group=False, deleted_at__isnull=True
    ).first()
    difference_account = Account.objects.filter(company=company, code="5106",
                                                deleted_at__isnull=True).first()
    if not (stock_account and difference_account):
        raise PostingError("STOCK_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة: مخزون أو فروق تقييم المخزون.")
    value_change = Decimal(value_change or 0)
    if value_change == 0:
        return None
    if value_change < 0:
        lines = [
            GLLine(account_id=difference_account.id, debit=-value_change, remarks="فروق جرد"),
            GLLine(account_id=stock_account.id, credit=-value_change, remarks="فروق جرد"),
        ]
    else:
        lines = [
            GLLine(account_id=stock_account.id, debit=value_change, remarks="فروق جرد"),
            GLLine(account_id=difference_account.id, credit=value_change, remarks="فروق جرد"),
        ]
    return post_voucher(company=company, voucher_type="Stock Reconciliation",
                        voucher_id=voucher_id or f"COUNT-{posting_date}", posting_date=posting_date,
                        lines=lines, actor=actor, request_id=request_id, allow_rounding=False,
                        permission=None)


def return_cogs(invoice, quantities=None, posting_date=None, actor=None, request_id="",
                reason="مرتجع مبيعات", full=False):
    """رجّع البضاعة للمخزن واعكس تكلفتها.

    `quantities` = {line_id: qty} للمرتجع الجزئي، أو None للمرتجع الكامل.
    المرتجع الكامل بيعكس ترحيل COGS الأصلي؛ الجزئي بيرحّل قيد عكس بالتكلفة
    اللي خرجت بيها الكمية فعلًا (نفس سعر الصرف المسجل في حركة المخزون).
    """
    from apps.ledger.models import Posting
    from apps.ledger.services import reverse_posting
    from apps.stock.models import StockLedgerEntry
    from apps.stock.services import receive

    stock_account = Account.objects.filter(
        company=invoice.company, account_type="stock", is_group=False, deleted_at__isnull=True
    ).first()
    cogs_account = Account.objects.filter(
        company=invoice.company, code="5101", deleted_at__isnull=True
    ).first()

    returned_value = Decimal("0")
    moved = 0
    when = posting_date or invoice.posting_date
    for line in invoice.lines.select_related("item", "warehouse"):
        if not (line.item_id and line.item.is_stock_item and line.warehouse_id):
            continue
        if quantities is None:
            qty = Decimal(line.quantity or 0)
        else:
            qty = Decimal(quantities.get(line.id) or 0)
        if qty <= 0:
            continue
        original = StockLedgerEntry.objects.filter(
            company=invoice.company, item=line.item, warehouse=line.warehouse,
            voucher_type="Sales Invoice", voucher_id=invoice.doc_number, qty_change__lt=0,
        ).order_by("id").first()
        rate = original.rate if original is not None else (line.item.valuation_rate or Decimal("0"))
        receive(
            invoice.company, item=line.item, warehouse=line.warehouse, qty=qty, rate=rate,
            posting_date=when, voucher_type="Credit Note", voucher_id=invoice.doc_number,
            remarks=(reason or "مرتجع مبيعات")[:150], allow_backdated=True,
        )
        returned_value += Decimal(qty) * Decimal(rate or 0)
        moved += 1

    if not moved or returned_value == 0:
        return None

    if full:
        original_cogs = Posting.objects.filter(
            company=invoice.company, voucher_type="Stock Entry",
            voucher_id=f"COGS-{invoice.doc_number}", status="posted",
        ).first()
        if original_cogs is not None:
            return reverse_posting(original_cogs, actor=actor, reason=reason or "مرتجع مبيعات",
                                   request_id=request_id, posting_date=when)

    if not (stock_account and cogs_account):
        raise PostingError("STOCK_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة: مخزون أو تكلفة مبيعات.")
    return post_voucher(
        company=invoice.company, voucher_type="Stock Entry",
        voucher_id=f"COGS-RET-{invoice.doc_number}",
        posting_date=when,
        lines=[
            GLLine(account_id=stock_account.id, debit=returned_value,
                   cost_center_id=invoice.cost_center_id, remarks="مرتجع مخزون"),
            GLLine(account_id=cogs_account.id, credit=returned_value,
                   cost_center_id=invoice.cost_center_id, remarks="عكس تكلفة مبيعات"),
        ],
        actor=actor, request_id=request_id, allow_rounding=False, permission=None,
    )

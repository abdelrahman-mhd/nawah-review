"""Goods received not invoiced (GRNI, scenario 12).

Stock arrives before the supplier invoice: the value sits in a liability
account until the invoice is matched, so the ledger never invents a payable
that no document supports.
"""
from decimal import Decimal

from django.db import transaction

from apps.accounts.models import Account
from apps.ledger.services import GLLine, PostingError, post_voucher
from apps.stock.services import receive

GRNI_CODE = "2106"


def _accounts(company):
    stock = Account.objects.filter(company=company, account_type="stock", is_group=False,
                                   deleted_at__isnull=True).first()
    grni = Account.objects.filter(company=company, code=GRNI_CODE, deleted_at__isnull=True).first()
    payable = Account.objects.filter(company=company, account_type="payable", is_group=False,
                                     deleted_at__isnull=True).first()
    if not (stock and grni and payable):
        raise PostingError("STOCK_ACCOUNTS_MISSING",
                           "شجرة الحسابات ناقصة: مخزون أو بضاعة مستلمة لم تُفوتر أو موردون.")
    return stock, grni, payable


def receive_without_invoice(company, *, lines, posting_date, supplier_name="", actor=None,
                            request_id="", voucher_id="", cost_center_id=None):
    """Receive goods now; the liability waits in GRNI until the invoice arrives."""
    stock, grni, _ = _accounts(company)
    total = Decimal("0")
    with transaction.atomic():
        for line in lines:
            entry = receive(company, item=line["item"], warehouse=line["warehouse"],
                            qty=line["qty"], rate=line["rate"], posting_date=posting_date,
                            voucher_type="Purchase Receipt", voucher_id=supplier_name[:60],
                            remarks="استلام بلا فاتورة")
            total += entry.value_change
        posting = post_voucher(
            company=company, voucher_type="Purchase Receipt",
            voucher_id=voucher_id or f"GRNI-{posting_date}-{supplier_name[:40]}",
            posting_date=posting_date,
            lines=[GLLine(account_id=stock.id, debit=total, cost_center_id=cost_center_id,
                          remarks="مخزون مستلم"),
                   GLLine(account_id=grni.id, credit=total, cost_center_id=cost_center_id,
                          remarks="بضاعة مستلمة لم تُفوتر")],
            actor=actor, request_id=request_id, allow_rounding=False, permission=None,
        )
    return posting, total


def clear_grni(company, *, amount, posting_date, supplier_name="", actor=None, request_id="",
               vat_amount=0, voucher_id="", cost_center_id=None):
    """The invoice arrived: move the liability from GRNI to the supplier.

    vat_amount adds the purchase VAT that the invoice carries but the receipt
    never did, so payable equals the invoice total while GRNI returns to zero.
    """
    _, grni, payable = _accounts(company)
    amount = Decimal(amount or 0)
    vat = Decimal(str(vat_amount or 0))
    if amount <= 0:
        raise PostingError("INVALID_AMOUNT", "مبلغ مطابقة الفاتورة يجب أن يكون أكبر من صفر.")
    lines = [GLLine(account_id=grni.id, debit=amount, cost_center_id=cost_center_id,
                    remarks="إقفال بضاعة مستلمة"),
             GLLine(account_id=payable.id, credit=amount + vat, cost_center_id=cost_center_id,
                    remarks=supplier_name or "موردون")]
    if vat:
        tax = Account.objects.filter(company=company, account_type="tax", is_group=False,
                                     deleted_at__isnull=True).first()
        if tax is None:
            raise PostingError("TAX_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة: حساب الضريبة.")
        lines.append(GLLine(account_id=tax.id, debit=vat, cost_center_id=cost_center_id,
                            remarks="ضريبة مشتريات"))
    return post_voucher(
        company=company, voucher_type="Purchase Invoice",
        voucher_id=voucher_id or f"GRNI-CLEAR-{posting_date}-{supplier_name[:40]}",
        posting_date=posting_date, lines=lines,
        actor=actor, request_id=request_id, allow_rounding=False, permission=None,
    )

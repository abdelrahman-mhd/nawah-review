"""Egyptian VAT: 14% standard rate (law 149 of 2026).

Provenance: original code, written from the published Egyptian VAT rate. No
ERPNext code is used here; ERPNext's tax-template engine is tied to its
invoice doctypes and will be transferred with Phase 1 invoices.
"""
from decimal import Decimal, ROUND_HALF_UP

from apps.accounts.models import Account
from apps.ledger.services import GLLine, PostingError, post_voucher

VAT_STANDARD_RATE = Decimal("0.14")
VAT_ZERO_RATE = Decimal("0")
CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def vat_breakdown(net, rate=VAT_STANDARD_RATE, inclusive=False):
    """Split an amount into net / VAT / total. `inclusive` treats the amount as VAT-inclusive."""
    amount = _money(net)
    rate = Decimal(rate)
    if inclusive:
        net_amount = _money(amount / (1 + rate))
        vat = _money(amount - net_amount)
        return {"net": net_amount, "vat": vat, "total": amount, "rate": rate}
    vat = _money(amount * rate)
    return {"net": amount, "vat": vat, "total": _money(amount + vat), "rate": rate}


def _first_account(company, **filters):
    return Account.objects.filter(company=company, deleted_at__isnull=True, is_group=False, **filters).first()


def post_sales_vat(company, posting_date, net, *, voucher_id, rate=VAT_STANDARD_RATE,
                   inclusive=False, actor=None, receivable_account=None, revenue_account=None,
                   tax_account=None, request_id=""):
    """Post a taxable sale: debit receivable, credit revenue, credit VAT payable."""
    breakdown = vat_breakdown(net, rate=rate, inclusive=inclusive)
    receivable = receivable_account or _first_account(company, account_type="receivable")
    revenue = revenue_account or _first_account(company, root_type="income")
    tax = tax_account or _first_account(company, account_type="tax")
    if not (receivable and revenue and tax):
        raise PostingError(
            "TAX_ACCOUNTS_MISSING",
            "شجرة الحسابات ناقصة: مطلوب حساب عملاء وحساب إيرادات وحساب ضريبة القيمة المضافة.",
        )
    lines = [
        GLLine(account_id=receivable.id, debit=breakdown["total"], remarks="فاتورة بيع"),
        GLLine(account_id=revenue.id, credit=breakdown["net"], remarks="إيراد"),
    ]
    if breakdown["vat"] > 0:
        lines.append(GLLine(account_id=tax.id, credit=breakdown["vat"], remarks="ضريبة قيمة مضافة ١٤٪"))
    posting = post_voucher(
        company=company, voucher_type="Sales Invoice", voucher_id=voucher_id,
        posting_date=posting_date, lines=lines, actor=actor, request_id=request_id,
        allow_rounding=False,
    )
    return posting, breakdown


def post_purchase_vat(company, posting_date, net, *, voucher_id, rate=VAT_STANDARD_RATE,
                      inclusive=False, actor=None, payable_account=None, expense_account=None,
                      tax_account=None, request_id=""):
    """Post a taxable purchase: debit expense, debit input VAT, credit payable."""
    breakdown = vat_breakdown(net, rate=rate, inclusive=inclusive)
    payable = payable_account or _first_account(company, account_type="payable")
    expense = expense_account or _first_account(company, root_type="expense")
    tax = tax_account or _first_account(company, account_type="tax")
    if not (payable and expense and tax):
        raise PostingError(
            "TAX_ACCOUNTS_MISSING",
            "شجرة الحسابات ناقصة: مطلوب حساب موردين وحساب مصروفات وحساب ضريبة القيمة المضافة.",
        )
    lines = [
        GLLine(account_id=expense.id, debit=breakdown["net"], remarks="فاتورة شراء"),
        GLLine(account_id=payable.id, credit=breakdown["total"], remarks="موردون"),
    ]
    if breakdown["vat"] > 0:
        lines.append(GLLine(account_id=tax.id, debit=breakdown["vat"], remarks="ضريبة مشتريات ١٤٪"))
    posting = post_voucher(
        company=company, voucher_type="Purchase Invoice", voucher_id=voucher_id,
        posting_date=posting_date, lines=lines, actor=actor, request_id=request_id,
        allow_rounding=False,
    )
    return posting, breakdown

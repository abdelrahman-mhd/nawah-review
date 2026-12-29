"""Receipt and payment vouchers: settling invoices against cash or bank.

Provenance: original code. ERPNext's Payment Entry is not copied; the
against-voucher idea is kept, the allocation engine is not.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Account
from apps.core.models import NumberSequence
from apps.core.permissions import require_permission
from apps.ledger.models import Invoice, Payment
from apps.ledger.allocation import allocate
from apps.ledger.services import GLLine, PostingError, post_voucher

RECEIPT = "receipt"
PAYMENT = "payment"


def _first_account(company, **filters):
    return Account.objects.filter(company=company, deleted_at__isnull=True, is_group=False, **filters).first()


def _next_number(company, posting_date, kind):
    doc_type, prefix = ("receipt", "REC-") if kind == RECEIPT else ("payment", "PAY-")
    sequence, _ = NumberSequence.objects.get_or_create(
        company=company, doc_type=doc_type, fiscal_year=str(posting_date.year),
        defaults={"prefix": prefix},
    )
    return sequence.take()


def post_payment(company, *, posting_date, amount, kind=RECEIPT, party_name="", invoice=None,
                 cash_account=None, party_account=None, allocations=None, method=None,
                 actor=None, request_id=""):
    """Post a receipt (money in) or a payment (money out) and settle the invoice when covered."""
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, company, "payment.post")
    amount = Decimal(amount or 0)
    if amount <= 0:
        raise PostingError("INVALID_AMOUNT", "مبلغ السند يجب أن يكون أكبر من صفر.")
    if kind not in (RECEIPT, PAYMENT):
        raise PostingError("INVALID_KIND", "نوع السند غير معروف.")

    if invoice is not None and invoice.company_id != company.id:
        raise PostingError("COMPANY_MISMATCH", "الفاتورة لا تنتمي إلى هذه الشركة.")

    if method is not None and method.company_id != company.id:
        raise PostingError("COMPANY_MISMATCH", "طريقة الدفع لا تنتمي إلى هذه الشركة.")
    # حساب طريقة الدفع هو الحساب المقابل، إلا لو حُدِّد حساب صراحةً.
    cash = cash_account or (method.account if method is not None else None) \
        or _first_account(company, account_type="bank") or _first_account(company, account_type="cash")
    if cash is None:
        raise PostingError("NO_CASH_ACCOUNT", "لا يوجد حساب بنك أو نقدية في شجرة الحسابات.")

    if party_account is None:
        party_account = (
            _first_account(company, account_type="receivable" if kind == RECEIPT else "payable")
        )
    if party_account is None:
        raise PostingError("NO_PARTY_ACCOUNT", "لا يوجد حساب عملاء أو موردين في شجرة الحسابات.")

    with transaction.atomic():
        payment = Payment.objects.create(
            company=company, kind=kind, posting_date=posting_date, party_name=party_name,
            amount=amount, invoice=invoice, method=method,
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        payment.doc_number = _next_number(company, posting_date, kind)
        payment.save(update_fields=["doc_number"])

        if kind == RECEIPT:
            lines = [
                GLLine(account_id=cash.id, debit=amount, remarks="سند قبض"),
                GLLine(account_id=party_account.id, credit=amount, remarks=party_name or "عميل"),
            ]
        else:
            lines = [
                GLLine(account_id=party_account.id, debit=amount, remarks=party_name or "مورد"),
                GLLine(account_id=cash.id, credit=amount, remarks="سند دفع"),
            ]
        posting = post_voucher(
            company=company, voucher_type="Receipt" if kind == RECEIPT else "Payment",
            voucher_id=payment.doc_number, posting_date=posting_date, lines=lines,
            actor=actor, request_id=request_id, allow_rounding=False, permission=None,
        )
        payment.posting = posting
        payment.status = "posted"
        payment.save(update_fields=["posting", "status"])

        if allocations:
            allocate(payment, list(allocations))
        elif invoice is not None:
            from apps.ledger.allocation import invoice_remaining

            # never allocate more than the invoice still owes; the rest stays an advance
            allocate(payment, [(invoice, min(payment.amount, invoice_remaining(invoice)))])
    return payment

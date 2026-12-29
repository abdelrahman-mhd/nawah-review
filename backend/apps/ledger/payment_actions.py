"""إلغاء سند قبض/دفع: قيد عكسي، فك التخصيصات، وإرجاع حالة الفواتير.

السند بيتلغى ولا بيتمسح: القيد العكسي بيفضل في السجل، والتخصيصات بتتفك،
وحالة كل فاتورة كانت متخصّصة بتتحسب من جديد (مدفوعة / معتمدة).
"""
from decimal import Decimal

from django.db import transaction

from apps.core.permissions import require_permission
from apps.ledger.allocation import invoice_remaining
from apps.ledger.models import Invoice, Payment, PaymentAllocation
from apps.ledger.services import PostingError, reverse_posting


class PaymentError(Exception):
    def __init__(self, message):
        self.message = message
        super().__init__(message)


def _refresh_status(invoice):
    remaining = invoice_remaining(invoice)
    if remaining <= Decimal("0") and invoice.status in ("posted", "partially_returned"):
        invoice.status = "paid"
        invoice.save(update_fields=["status"])
    elif remaining > Decimal("0") and invoice.status == "paid":
        invoice.status = "posted"
        invoice.save(update_fields=["status"])


@transaction.atomic
def cancel_payment(payment, actor=None, reason=""):
    """يلغي سندًا مرحّلًا. بيرفض السند الملغي، وبيسجّل قيد عكسي بسبب الإلغاء."""
    if payment.status != "posted":
        raise PaymentError("السند ده ملغي بالفعل.")
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, payment.company, "payment.post")
    if payment.posting_id:
        try:
            reverse_posting(payment.posting, actor=actor,
                            reason=reason or f"إلغاء السند {payment.doc_number or payment.pk}")
        except PostingError as error:
            raise PaymentError(getattr(error, "message", str(error)))
    invoices = list(
        Invoice.objects.filter(allocations__payment=payment).distinct()
    )
    PaymentAllocation.objects.filter(payment=payment).delete()
    for invoice in invoices:
        _refresh_status(invoice)
    payment.status = "cancelled"
    payment.save(update_fields=["status"])
    return payment

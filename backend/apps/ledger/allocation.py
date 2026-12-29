"""Payment allocation: settle one or many invoices, never over the amount (V3.2 §5.4)."""
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.ledger.models import Payment, PaymentAllocation


class AllocationError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def allocated_to(invoice) -> Decimal:
    total = PaymentAllocation.objects.filter(invoice=invoice).aggregate(s=Sum("amount"))["s"]
    return total or Decimal("0")


def invoice_remaining(invoice) -> Decimal:
    return (Decimal(invoice.grand_total or 0) - Decimal(invoice.returned_total or 0)
            - allocated_to(invoice))


def allocate(payment: Payment, allocations) -> None:
    """Record allocations for a posted receipt and settle invoices that are covered.

    `allocations` is a list of (invoice, amount). Leftover money stays as an
    unallocated advance instead of turning any invoice negative.
    """
    total = sum((Decimal(amount) for _, amount in allocations), Decimal("0"))
    if total > Decimal(payment.amount or 0):
        raise AllocationError("مجموع التخصيص أكبر من مبلغ السند.")
    with transaction.atomic():
        for invoice, amount in allocations:
            amount = Decimal(amount)
            if amount <= 0:
                continue
            if invoice.company_id != payment.company_id:
                raise AllocationError("الفاتورة لا تنتمي إلى شركة السند.")
            if amount > invoice_remaining(invoice):
                raise AllocationError(f"التخصيص أكبر من المتبقي على الفاتورة {invoice.doc_number}.")
            PaymentAllocation.objects.create(payment=payment, invoice=invoice, amount=amount)
        for invoice, _ in allocations:
            if invoice_remaining(invoice) <= 0 and invoice.status in ("posted", "partially_returned"):
                invoice.status = "paid"
                invoice.save(update_fields=["status"])

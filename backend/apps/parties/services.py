"""Credit limit checks for a customer (V3.2 §5.2)."""
from decimal import Decimal

from django.db.models import Sum

from apps.ledger.models import Invoice


class CreditLimitExceeded(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def outstanding_for(party) -> Decimal:
    """Unsettled balance of the party's posted invoices."""
    invoices = Invoice.objects.filter(company=party.company, party=party, status="posted")
    total = Decimal("0")
    for invoice in invoices:
        paid = sum((p.amount for p in invoice.payments.filter(status="posted")), Decimal("0"))
        returned = Decimal(invoice.returned_total or 0)
        total += invoice.grand_total - paid - returned
    return total


def credit_status(party) -> dict:
    """حالة حد الائتمان: الحد، المستحق الحالي، والمتاح — بلا أي استثناء."""
    limit = Decimal(party.credit_limit or 0)
    outstanding = outstanding_for(party)
    available = (limit - outstanding) if limit > 0 else None
    return {"limit": limit, "outstanding": outstanding, "available": available}


def check_credit_limit(party, new_amount) -> None:
    """Refuse a new sale that pushes the party above its credit limit.

    الرسالة تذكر المتاح صراحةً (الخطة §٤٫٢: «فاتورة تتجاوز الحد تُرفض برسالة تذكر المتاح»).
    """
    status = credit_status(party)
    limit = status["limit"]
    if limit <= 0:
        return
    new_amount = Decimal(new_amount or 0)
    available = status["available"]
    if new_amount > available:
        raise CreditLimitExceeded(
            f"فاتورة العميل «{party.name}» بمبلغ {new_amount} تتجاوز حد الائتمان. "
            f"الحد {limit}، المستحق الحالي {status['outstanding']}، والمتاح {available} — "
            f"الزيادة المطلوبة {new_amount - available}."
        )

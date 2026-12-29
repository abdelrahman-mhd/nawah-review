"""Sales report: what was sold, to whom, and what came back (V3.2 §8).

Provenance: original code. Built from posted invoices and their return totals,
so the figures always match the ledger.
"""
from decimal import Decimal

from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth

from apps.ledger.models import Invoice

SOLD_STATES = ["posted", "paid", "partially_returned", "returned"]


def sales_report(company, date_from=None, date_to=None):
    invoices = Invoice.objects.filter(company=company, kind="sales", status__in=SOLD_STATES)
    if date_from:
        invoices = invoices.filter(posting_date__gte=date_from)
    if date_to:
        invoices = invoices.filter(posting_date__lte=date_to)

    totals = invoices.aggregate(
        net=Sum("net_total"), vat=Sum("vat_total"), gross=Sum("grand_total"),
        discount=Sum("discount_total"), returned=Sum("returned_total"), count=Count("id"),
    )
    rows = (
        invoices.values("customer_name")
        .annotate(net=Sum("net_total"), vat=Sum("vat_total"), gross=Sum("grand_total"),
                  returned=Sum("returned_total"), count=Count("id"))
        .order_by("-gross")
    )
    monthly = (
        invoices.annotate(month=TruncMonth("posting_date"))
        .values("month")
        .annotate(net=Sum("net_total"), vat=Sum("vat_total"), gross=Sum("grand_total"),
                  returned=Sum("returned_total"), count=Count("id"))
        .order_by("month")
    )
    return {
        "totals": {key: (value or Decimal("0")) for key, value in totals.items()},
        "rows": list(rows),
        "monthly": list(monthly),
        "date_from": date_from,
        "date_to": date_to,
    }

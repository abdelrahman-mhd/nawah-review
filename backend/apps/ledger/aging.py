"""Receivables aging and party statements (V3.2 §5.4)."""
from datetime import date
from decimal import Decimal

from django.db.models import Sum

from apps.ledger.models import Invoice

OPEN_STATES = ["posted", "partially_returned"]
BUCKETS = [(0, 30, "0-30"), (31, 60, "31-60"), (61, 90, "61-90"), (91, None, ">90")]


def aging(company, as_of=None, kind="sales"):
    """Outstanding balance per party, bucketed by days since the invoice date."""
    as_of = as_of or date.today()
    rows = {}
    # One query: the allocations are summed in the database, not per invoice.
    invoices = (
        Invoice.objects.filter(company=company, kind=kind, status__in=OPEN_STATES)
        .annotate(allocated=Sum("allocations__amount"))
        .order_by("posting_date", "id")
    )
    for invoice in invoices:
        remaining = (Decimal(invoice.grand_total or 0) - Decimal(invoice.returned_total or 0)
                     - Decimal(invoice.allocated or 0))
        if remaining <= 0:
            continue
        days = (as_of - invoice.posting_date).days
        row = rows.setdefault(invoice.customer_name, {
            "party": invoice.customer_name, "total": Decimal("0"),
            "buckets": {label: Decimal("0") for _, _, label in BUCKETS}, "invoices": [],
        })
        for low, high, label in BUCKETS:
            if days >= low and (high is None or days <= high):
                row["buckets"][label] += remaining
                break
        row["total"] += remaining
        row["invoices"].append({"invoice": invoice, "remaining": remaining, "days": days})
    result = sorted(rows.values(), key=lambda r: r["total"], reverse=True)
    return {
        "as_of": as_of,
        "rows": result,
        "labels": [label for _, _, label in BUCKETS],
        "total": sum((row["total"] for row in result), Decimal("0")),
    }


def party_statement(company, party_name, kind="sales", date_from=None, date_to=None):
    """Every invoice, return and receipt for one party, oldest first.

    With a date range the earlier movement becomes an opening balance, so the
    period rows, the period totals and the closing balance all reconcile:
    opening + debit − credit = closing.
    """
    invoices = (
        Invoice.objects.filter(company=company, customer_name=party_name, kind=kind)
        .prefetch_related("allocations__payment")
        .order_by("posting_date", "id")
    )
    entries = []
    balance = Decimal("0")
    for invoice in invoices:
        balance += invoice.grand_total
        entries.append({"date": invoice.posting_date, "label": f"فاتورة {invoice.doc_number or invoice.id}",
                        "debit": invoice.grand_total, "credit": Decimal("0"), "balance": balance})
        if invoice.returned_total:
            balance -= invoice.returned_total
            entries.append({"date": invoice.posting_date, "label": "مرتجع",
                            "debit": Decimal("0"), "credit": invoice.returned_total, "balance": balance})
        for allocation in sorted(invoice.allocations.all(), key=lambda a: a.id):
            balance -= allocation.amount
            entries.append({"date": allocation.payment.posting_date,
                            "label": f"سند {allocation.payment.doc_number}",
                            "debit": Decimal("0"), "credit": allocation.amount, "balance": balance})

    opening = Decimal("0")
    if date_from is not None:
        opening = sum((row["debit"] - row["credit"] for row in entries if row["date"] < date_from),
                      Decimal("0"))
    period = [row for row in entries
              if (date_from is None or row["date"] >= date_from)
              and (date_to is None or row["date"] <= date_to)]
    running = opening
    for row in period:
        running += row["debit"] - row["credit"]
        row["balance"] = running
    total_debit = sum((row["debit"] for row in period), Decimal("0"))
    total_credit = sum((row["credit"] for row in period), Decimal("0"))
    closing = opening + total_debit - total_credit
    return {
        "party": party_name, "entries": period, "balance": closing,
        "opening": opening, "total_debit": total_debit, "total_credit": total_credit,
        "closing": closing, "date_from": date_from, "date_to": date_to,
        "reconciles": closing == (opening + total_debit - total_credit),
    }
